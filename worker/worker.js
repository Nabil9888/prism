const GEMINI_API_URL = 'https://generativelanguage.googleapis.com/v1beta/models/';
const DEFAULT_MODEL = 'gemini-3.1-flash-lite';
const ALLOWED_ORIGIN = 'https://nabil9888.github.io';
const WORD_RE = /^[\p{L}\p{M}'’\-\u200c\u200d]+$/u;
const RETRY_AFTER_SECONDS = '60';
const DEFAULT_DAILY_LIMIT = 200;
const CORS_HEADERS = {
  'Access-Control-Allow-Origin': ALLOWED_ORIGIN,
  'Access-Control-Allow-Methods': 'GET, POST, OPTIONS',
  'Access-Control-Allow-Headers': 'Accept, Content-Type',
  'Vary': 'Origin',
};

function cleanWord(value) {
  const word = String(value || '').trim().toLowerCase();
  return word.length <= 60 && WORD_RE.test(word) && /\p{L}/u.test(word) ? word : '';
}

function buildPrompt(word, language) {
  return (
    `Write one dictionary entry for the word or phrase ${JSON.stringify(word)} (language code ${language}). ` +
    "Use clear, simple English for definitions. Use examples in the word's own language when possible. " +
    'Return only JSON with this shape: ' +
    '{"word":"...","phonetic":"...","meanings":[{"partOfSpeech":"...",' +
    '"definitions":[{"definition":"...","example":"..."}],' +
    '"synonyms":["..."],"antonyms":["..."]}]}. ' +
    'Give at most 2 parts of speech, 3 definitions each, and 6 synonyms and antonyms each.'
  );
}

function parseGeminiJson(text) {
  const cleaned = String(text || '').trim()
    .replace(/^```(?:json)?\s*/i, '')
    .replace(/\s*```$/i, '');
  try {
    const value = JSON.parse(cleaned);
    return value && typeof value === 'object' && !Array.isArray(value) ? value : null;
  } catch {
    return null;
  }
}

async function askGemini(prompt, env, image = null, maxTokens = 800) {
  const key = (env.GEMINI_API_KEY || '').trim();
  if (!key) return null;
  const model = (env.GEMINI_MODEL || DEFAULT_MODEL).trim() || DEFAULT_MODEL;
  const contentParts = [];
  if (image && image.mimeType && image.data) {
    contentParts.push({inline_data: {mime_type: image.mimeType, data: image.data}});
  }
  contentParts.push({text: prompt});
  const body = JSON.stringify({
    contents: [{parts: contentParts}],
    generationConfig: {
      responseMimeType: 'application/json',
      temperature: 0.3,
      maxOutputTokens: maxTokens,
      thinkingConfig: {thinkingBudget: 0},
    },
  });
  for (let attempt = 0; attempt < 2; attempt++) {
    try {
      const response = await fetch(GEMINI_API_URL + encodeURIComponent(model) + ':generateContent', {
        method: 'POST',
        headers: {'Content-Type': 'application/json', 'x-goog-api-key': key},
        body,
        signal: AbortSignal.timeout(25000),
      });
      if (!response.ok) {
        const retryable = response.status === 429 || response.status >= 500;
        if (!retryable) return null;
      } else {
        const payload = await response.json();
        const parts = payload?.candidates?.[0]?.content?.parts || [];
        const entry = parseGeminiJson(parts.map(part => part?.text || '').join(''));
        if (entry) return entry;
      }
    } catch {
      // Timeout, network error, or bad JSON: retry once below.
    }
    if (attempt === 0) await new Promise(resolve => setTimeout(resolve, 200));
  }
  return null;
}

const IMAGE_DATA_URL_RE = /^data:image\/(png|jpe?g|webp|gif);base64,([A-Za-z0-9+/=\s]+)$/;

function parseImageDataUrl(value) {
  const match = IMAGE_DATA_URL_RE.exec(String(value || '').trim());
  if (!match) return null;
  const ext = match[1].toLowerCase();
  const mimeType = ext === 'jpg' || ext === 'jpeg' ? 'image/jpeg' : 'image/' + ext;
  const data = match[2].replace(/\s+/g, '');
  if (data.length > 8000000) return null;
  return {mimeType, data};
}

function buildImagePrompt() {
  return (
    'Look at this image and describe it for a search engine. Use clear, simple English. ' +
    'Return only JSON with this shape: {"description":"...","query":"...","tags":["..."]}. ' +
    'description: one or two sentences about what the image shows. ' +
    'query: a short web search query (2 to 8 words) that finds information or similar images. ' +
    'tags: up to 5 short keywords.'
  );
}

function buildImageAnswer(entry) {
  if (!entry || typeof entry !== 'object' || typeof entry.description !== 'string') return null;
  const description = entry.description.trim().slice(0, 1000);
  if (!description) return null;
  const query = String(entry.query || '').trim().slice(0, 120);
  const tags = Array.isArray(entry.tags)
    ? entry.tags.map(tag => String(tag || '').trim().slice(0, 40)).filter(Boolean).slice(0, 5)
    : [];
  return {
    text: description,
    query,
    tags,
    kind: 'image',
    label: 'Image search',
    citations: [],
    note: 'Image described by Google Gemini. Check the results.',
  };
}

function resolveHttpUrl(value, base) {
  try {
    const url = new URL(String(value || '').trim(), base);
    return url.protocol === 'http:' || url.protocol === 'https:' ? url.href : '';
  } catch {
    return '';
  }
}

function thumbPriority(value) {
  try {
    const host = new URL(value).hostname.toLowerCase();
    return /(^|\.)((?:ts\d+\.)?mm\.bing\.net|bing\.(?:net|com)|pinimg\.com|staticflickr\.com|wikimedia\.org)$/.test(host) ? 0 : 1;
  } catch {
    return 1;
  }
}

async function searxngImageSearch(query, env, limit = 12) {
  const base = String(env.SEARXNG_URL || '').trim().replace(/\/+$/, '');
  const cleanQuery = String(query || '').trim().slice(0, 120);
  if (!base || !cleanQuery) return [];
  try {
    const url = base + '/search?' + new URLSearchParams({
      q: cleanQuery, format: 'json', categories: 'images', safesearch: '1',
    }).toString();
    const response = await fetch(url, {
      headers: {'Accept': 'application/json', 'User-Agent': 'PrismSearch/2.0'},
      signal: AbortSignal.timeout(15000),
    });
    if (!response.ok) return [];
    const payload = await response.json();
    const results = Array.isArray(payload && payload.results) ? payload.results : [];
    const images = [];
    for (const item of results) {
      if (!item || typeof item !== 'object' || images.length >= 40) continue;
      const origin = resolveHttpUrl(item.url || '', base);
      const image = resolveHttpUrl(item.img_src || item.thumbnail_src || '', base);
      if (!origin || !image) continue;
      const thumb = resolveHttpUrl(item.thumbnail_src || '', base) || image;
      images.push({
        title: String(item.title || '').trim().slice(0, 200),
        url: origin.slice(0, 500),
        image: image.slice(0, 500),
        thumbnail: thumb.slice(0, 500),
        source: String(item.source || '').trim().slice(0, 120),
        resolution: String(item.resolution || '').trim().slice(0, 40),
      });
    }
    return images.sort((a, b) => thumbPriority(a.thumbnail) - thumbPriority(b.thumbnail)).slice(0, limit);
  } catch {
    return [];
  }
}

async function wikipediaImageSearch(query, limit = 12) {
  const cleanQuery = String(query || '').trim().slice(0, 120);
  if (!cleanQuery) return [];
  try {
    const params = new URLSearchParams({
      action: 'query',
      generator: 'search',
      gsrsearch: cleanQuery,
      gsrlimit: String(Math.min(limit, 20)),
      prop: 'pageimages|info',
      piprop: 'thumbnail',
      pithumbsize: '320',
      inprop: 'url',
      format: 'json',
      origin: '*',
    });
    const response = await fetch('https://en.wikipedia.org/w/api.php?' + params.toString(), {
      headers: {'Accept': 'application/json', 'User-Agent': 'PrismSearch/2.0 (https://github.com/Nabil9888/prism)'},
      signal: AbortSignal.timeout(10000),
    });
    if (!response.ok) return [];
    const payload = await response.json();
    const pages = payload && payload.query && payload.query.pages ? payload.query.pages : {};
    const images = [];
    for (const page of Object.values(pages)) {
      if (!page || typeof page !== 'object' || images.length >= limit) continue;
      const thumbnail = page.thumbnail && page.thumbnail.source ? page.thumbnail.source : '';
      const pageUrl = page.fullurl || ('https://en.wikipedia.org/wiki/' + encodeURIComponent(String(page.title || '').replace(/ /g, '_')));
      if (!/^https?:\/\//i.test(thumbnail) || !/^https?:\/\//i.test(pageUrl)) continue;
      images.push({
        title: String(page.title || '').trim().slice(0, 200),
        url: pageUrl.slice(0, 500),
        image: thumbnail.slice(0, 500),
        thumbnail: thumbnail.slice(0, 500),
        source: 'Wikipedia',
        resolution: '',
      });
    }
    return images.slice(0, limit);
  } catch {
    return [];
  }
}

function cleanOverviewSources(value) {
  if (!Array.isArray(value)) return [];
  const items = [];
  const seen = new Set();
  for (const raw of value) {
    if (!raw || typeof raw !== 'object') continue;
    const url = String(raw.url || '').trim();
    if (!/^https?:\/\//i.test(url) || url.length > 500 || seen.has(url)) continue;
    seen.add(url);
    items.push({
      title: String(raw.title || '').trim().slice(0, 240) || url,
      url,
      domain: String(raw.domain || '').trim().slice(0, 120),
      text: String(raw.text || raw.snippet || raw.description || '').trim().slice(0, 1800),
    });
    if (items.length >= 8) break;
  }
  return items;
}

function buildOverviewPrompt(query, sources) {
  const context = sources.map((item, index) =>
    `[${index + 1}] ${item.title}\nURL: ${item.url}\nDomain: ${item.domain}\nExcerpt: ${item.text}`
  ).join('\n\n');
  const sourceRules = sources.length
    ? 'Use ONLY the numbered sources below. Do not use outside knowledge and do not invent facts, numbers, dates, names or URLs. If the sources disagree, say so neutrally. If the sources do not answer the query, say that clearly. Put inline citation markers like [1] or [2] immediately after every factual claim. Use only source numbers that exist below.'
    : 'No indexed pages or sources were found for this query, so answer from your general knowledge. If you are not sure or the topic is recent, say so clearly. Do not invent facts, statistics, dates, names or URLs. Do not include links or citation markers like [1].';
  return (
    'You write a neutral AI Overview for Prism Search. ' + sourceRules + ' ' +
    'Write a thorough, detailed answer in clear, simple English. Include as much information as possible. ' +
    'Return only JSON with this shape: {"summary":"...","bullets":["...","..."],"table":{"headers":["...","..."],"rows":[["...","..."]]}}. ' +
    'Start with a comprehensive direct answer of 6 to 8 sentences. Then add 8 to 12 detailed bullet points with key facts, context, examples, causes, effects, benefits, risks and limits. ' +
    'Add a comparison table when it helps organize important details; otherwise set table to null. Keep the tone neutral, factual and detailed. Do not add a source list or markdown links.\n\n' +
    'Query: ' + JSON.stringify(query) + '\n\n' +
    (sources.length ? 'Numbered sources:\n' + context : 'Sources: (none)')
  );
}

function buildOverviewEntry(query, entry, sources) {
  if (!entry || typeof entry !== 'object') return null;
  const clean = value => primifyText(String(value || '')).replace(/\s+/g, ' ').trim();
  const summary = clean(entry.summary || entry.answer || '').slice(0, 4000);
  const bullets = Array.isArray(entry.bullets)
    ? entry.bullets.map(item => clean(item).slice(0, 700)).filter(Boolean).slice(0, 12)
    : [];
  let table = null;
  if (entry.table && typeof entry.table === 'object') {
    const headers = Array.isArray(entry.table.headers)
      ? entry.table.headers.map(item => clean(item).slice(0, 100)).filter(Boolean).slice(0, 5) : [];
    const rows = Array.isArray(entry.table.rows)
      ? entry.table.rows.filter(Array.isArray).slice(0, 8).map(row =>
        row.slice(0, headers.length).map(cell => clean(cell).slice(0, 400))) : [];
    if (headers.length && rows.length) table = {headers, rows};
  }
  if (!summary && !bullets.length && !table) return null;
  const cards = sources.map((source, index) => ({
    id: index + 1, marker: `[${index + 1}]`, title: source.title, url: source.url,
    domain: source.domain, snippet: source.text.slice(0, 500),
  }));
  const sections = [];
  if (bullets.length) sections.push({type: 'bullets', items: bullets});
  if (table) sections.push({type: 'table', headers: table.headers, rows: table.rows});
  const note = cards.length
    ? 'AI Overview built from the cited sources. Check the linked pages for details.'
    : 'Answered by AI from general knowledge. No cited sources were found. Check important facts.';
  return {
    query, summary, sections, sources: cards, citations: cards, grounded: cards.length > 0,
    answer: {kind: 'ai_overview', label: 'AI Overview', text: summary, summary, sections,
             sources: cards, citations: cards, note},
    note,
  };
}

function cleanPrimContext(value) {
  if (!Array.isArray(value)) return [];
  const items = [];
  for (const raw of value) {
    if (!raw || typeof raw !== 'object') continue;
    const url = String(raw.url || '').trim();
    if (!/^https?:\/\//i.test(url) || url.length > 500) continue;
    items.push({
      title: String(raw.title || '').trim().slice(0, 200) || url,
      url,
      domain: String(raw.domain || '').trim().slice(0, 120),
      text: String(raw.text || '').trim().slice(0, 700),
    });
    if (items.length >= 6) break;
  }
  return items;
}

function buildPrimPrompt(question, context) {
  const sources = context.map((item, index) =>
    `[${index + 1}] ${item.title}\nURL: ${item.url}\n${item.text}`
  ).join('\n\n');
  return (
    'You are prim, the assistant inside Prism Search. Answer as prim. ' +
    'The word "prim" means neat, precise, and proper. ' +
    'Prism is a small search engine built from scratch with its own index of about 1,100 web pages; a prism is also a glass shape that splits light into a spectrum. ' +
    'Prism ranks pages with BM25, title and heading boosts, phrase bonuses, and a PageRank authority score. ' +
    'It supports quoted phrases, AND/OR/NOT, -word exclusions, site: filters, after:/before: date filters, fuzzy spelling matches, snippets, quick answers copied from pages, and autocomplete. ' +
    'It runs on a local Python server or in the browser on a static host. ' +
    'prim answers using the top Prism search results as context and cites matching URLs. ' +
    'Use these facts when asked about prim or Prism. ' +
    'Do not introduce yourself and do not start the answer with "I am prim" or "As prim". ' +
    'Never mention Gemini, Google, or that you are a language model. ' +
    'Answer the question in clear, simple English. ' +
    'Use the search results below when they help. Do not invent facts or URLs. ' +
    'Return only JSON with this shape: {"answer":"...","citation_urls":["..."]}. ' +
    'citation_urls must contain only URLs from the search results that support the answer. ' +
    'Keep the answer under 120 words.\n\n' +
    'Question: ' + JSON.stringify(question) + '\n\n' +
    'Search results:\n' + (sources || '(none)')
  );
}

function primifyText(text) {
  return String(text || '').replace(/\b(?:google\s+gemini|gemini)\b/gi, 'prim');
}

function stripPrimIntro(text) {
  let value = String(text || '').trim();
  const re = /^(?:i\s*(?:'m|am)\s+prim\b(?:\s+here)?\s*[.,:;!\-–—]*\s*|(?:this\s+is\s+prim|as\s+prim|prim\s+here)\b\s*[.,:;!\-–—]+\s*)/i;
  while (true) {
    const cleaned = value.replace(re, '').trim();
    if (cleaned === value) return value;
    value = cleaned;
  }
}

function buildPrimAnswer(entry, context) {
  if (!entry || typeof entry !== 'object' || typeof entry.answer !== 'string') return null;
  const text = stripPrimIntro(primifyText(entry.answer.trim())).slice(0, 4000);
  if (!text) return null;
  const byUrl = new Map(context.map(item => [item.url, item]));
  const citations = [];
  const seen = new Set();
  const urls = Array.isArray(entry.citation_urls) ? entry.citation_urls : [];
  for (const raw of urls) {
    const url = String(raw || '').trim();
    if (!url || seen.has(url) || !byUrl.has(url)) continue;
    seen.add(url);
    const item = byUrl.get(url);
    citations.push({title: item.title || url, url, domain: item.domain || ''});
  }
  return {
    text,
    citations,
    kind: 'ai',
    label: 'prim',
    note: 'Answered by prim. Check the cited pages.',
  };
}

async function redditAccessToken(clientId, clientSecret) {
  try {
    const auth = btoa(clientId + ':' + clientSecret);
    const response = await fetch('https://www.reddit.com/api/v1/access_token', {
      method: 'POST',
      headers: {
        'Authorization': 'Basic ' + auth,
        'Content-Type': 'application/x-www-form-urlencoded',
        'User-Agent': 'PrismSearch/2.0 (by /u/prismsearch)',
      },
      body: 'grant_type=client_credentials',
      signal: AbortSignal.timeout(12000),
    });
    if (!response.ok) return '';
    const payload = await response.json();
    return String(payload && payload.access_token || '').trim();
  } catch {
    return '';
  }
}

function clientIp(request) {
  return (request.headers.get('CF-Connecting-IP') || '').trim() || 'unknown';
}

async function checkRateLimit(env, request, scope = 'dictionary') {
  const ipLimiter = env.DICTIONARY_IP_LIMITER;
  const globalLimiter = env.DICTIONARY_GLOBAL_LIMITER;
  if (!ipLimiter || typeof ipLimiter.limit !== 'function' || !globalLimiter || typeof globalLimiter.limit !== 'function') {
    return 'unavailable';
  }
  try {
    const ipResult = await ipLimiter.limit({key: scope + ':ip:' + clientIp(request)});
    if (!ipResult || !ipResult.success) return 'limited';
    const globalResult = await globalLimiter.limit({key: scope + ':global'});
    if (!globalResult || !globalResult.success) return 'limited';
    return 'allowed';
  } catch {
    return 'unavailable';
  }
}

function secondsUntilUtcMidnight(now = Date.now()) {
  const date = new Date(now);
  const nextMidnight = Date.UTC(date.getUTCFullYear(), date.getUTCMonth(), date.getUTCDate() + 1);
  return Math.max(1, Math.ceil((nextMidnight - now) / 1000));
}

async function consumeDailyBudget(env) {
  const binding = env.DICTIONARY_DAILY_BUDGET;
  if (!binding || typeof binding.idFromName !== 'function' || typeof binding.get !== 'function') {
    return {status: 'unavailable'};
  }
  const configured = Number.parseInt(env.DAILY_GEMINI_LIMIT, 10);
  const limit = Number.isFinite(configured) && configured > 0 ? configured : DEFAULT_DAILY_LIMIT;
  try {
    const id = binding.idFromName('global');
    const stub = binding.get(id);
    const response = await stub.fetch('https://dictionary-budget.internal/consume', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({limit}),
    });
    if (!response.ok) return {status: 'unavailable'};
    const data = await response.json();
    if (!data || typeof data.allowed !== 'boolean') return {status: 'unavailable'};
    if (!data.allowed) {
      const retryAfter = Number(data.retryAfter) > 0 ? Math.ceil(Number(data.retryAfter)) : secondsUntilUtcMidnight();
      return {status: 'limited', retryAfter};
    }
    return {status: 'allowed'};
  } catch {
    return {status: 'unavailable'};
  }
}

function json(data, status, headers = {}) {
  return new Response(JSON.stringify(data), {
    status,
    headers: {'Content-Type': 'application/json; charset=utf-8', ...CORS_HEADERS, ...headers},
  });
}

export class DictionaryDailyBudget {
  constructor(state, env) {
    this.state = state;
    this.env = env;
  }

  async fetch(request) {
    const headers = {'Content-Type': 'application/json; charset=utf-8'};
    if (request.method !== 'POST') {
      return new Response(JSON.stringify({error: 'Method not allowed.'}), {status: 405, headers});
    }
    let payload;
    try {
      payload = await request.json();
    } catch {
      payload = null;
    }
    const limit = Number.parseInt(payload && payload.limit, 10);
    if (!Number.isFinite(limit) || limit < 1) {
      return new Response(JSON.stringify({error: 'Invalid limit.'}), {status: 400, headers});
    }
    const now = Date.now();
    const day = new Date(now).toISOString().slice(0, 10);
    let result;
    try {
      result = await this.state.storage.transaction(async txn => {
        const record = await txn.get('dailyCount');
        const count = record && record.day === day && Number.isInteger(record.count) ? record.count : 0;
        if (count >= limit) {
          return {allowed: false, day, count, limit, retryAfter: secondsUntilUtcMidnight(now)};
        }
        const next = count + 1;
        await txn.put('dailyCount', {day, count: next});
        return {allowed: true, day, count: next, limit};
      });
    } catch {
      return new Response(JSON.stringify({error: 'Budget storage unavailable.'}), {status: 500, headers});
    }
    return new Response(JSON.stringify(result), {status: 200, headers});
  }
}

// Sources with more Prism index hits come first, so the page finds its 6 chips early.
// Bluesky and Mastodon hashtags often have no index results, so they go last.
const TRENDING_SOURCES = [
  'x', 'google', 'newsapi', 'wikipedia', 'hackernews', 'lemmy',
  'spaceflight', 'bluesky', 'mastodon',
];
// Keep a wider pool than the page shows, so the page can pick the topics that match the Prism index.
const TRENDING_LIMIT = 18;
const TRENDING_MIN = 5;
const TRENDING_USER_AGENT = 'PrismSearchTrends/1.0 (https://github.com/Nabil9888/prism; hourly trending worker)';
const TRENDING_STOP_WORDS = new Set([
  'a', 'an', 'and', 'are', 'as', 'at', 'be', 'been', 'but', 'by', 'for', 'from',
  'has', 'have', 'he', 'here', 'her', 'his', 'how', 'i', 'if', 'in', 'into', 'is', 'it',
  'its', 'just', 'live', 'new', 'of', 'on', 'or', 'our', 'out', 'over', 'said',
  'says', 'she', 'so', 'than', 'that', 'the', 'their', 'them', 'then', 'there',
  'these', 'they', 'this', 'those', 'to', 'today', 'up', 'video', 'was', 'watch',
  'we', 'were', 'what', 'when', 'where', 'which', 'who', 'why', 'will', 'with',
  'you', 'your',
]);
const TRENDING_SPAM_WORDS = new Set([
  'free', 'giveaway', 'win', 'winner', 'click', 'subscribe', 'follow', 'followers',
  'like', 'share', 'promo', 'discount', 'coupon', 'deal', 'deals', 'buy', 'sale',
  'cheap', 'casino', 'betting', 'porn', 'xxx', 'http', 'https', 'www',
]);
const TRENDING_FALLBACK = [
  'photosynthesis', 'machine learning', 'climate change', 'quantum computing',
  'artificial intelligence', 'space exploration', 'renewable energy', 'web development',
];
const TREND_WORD_SPLIT_RE = /[\s_\-/|:;,.!?()\[\]{}"'“”‘’]+/;
const TREND_CLEAN_TOKEN_RE = /[^\w'+#&]/gu;

function splitTrendWords(text) {
  let value = String(text || '').replace(/https?:\/\/\S+/g, ' ').replace(/#/g, ' ');
  value = value.replace(/([a-z0-9])([A-Z])/g, '$1 $2').replace(/([A-Z]+)([A-Z][a-z])/g, '$1 $2');
  value = value.replace(TREND_WORD_SPLIT_RE, ' ');
  return value.replace(/\s+/g, ' ').trim();
}

function cleanTrendQuery(raw, maxWords = 4) {
  const kept = [];
  for (let token of splitTrendWords(raw).split(' ')) {
    token = String(token || '').replace(TREND_CLEAN_TOKEN_RE, '').replace(/^[#&+]+|[#&+]+$/g, '');
    if (!token || !/[\p{L}\p{N}]/u.test(token)) continue;
    const low = token.toLowerCase();
    if (TRENDING_STOP_WORDS.has(low) || TRENDING_SPAM_WORDS.has(low)) continue;
    kept.push(token);
    if (kept.length >= maxWords) break;
  }
  const query = kept.join(' ').trim();
  if (!query || query.length > 60 || /(.)\1{4,}/.test(query)) return '';
  return query;
}

async function fetchTrendText(url, extraHeaders = {}) {
  const response = await fetch(url, {
    headers: {
      'User-Agent': TRENDING_USER_AGENT,
      'Accept': 'application/json, application/rss+xml, application/xml, text/xml, */*',
      ...extraHeaders,
    },
    signal: AbortSignal.timeout(10000),
  });
  if (!response.ok) throw new Error('Trend source status ' + response.status);
  const text = await response.text();
  if (text.length > 2000000) throw new Error('Trend source response is too large.');
  return text;
}

async function fetchTrendJson(url, extraHeaders = {}) {
  return JSON.parse(await fetchTrendText(url, extraHeaders));
}

function trendNames(payload, key, fields) {
  const items = payload && typeof payload === 'object' && !Array.isArray(payload) ? payload[key] : payload;
  const names = [];
  for (const item of Array.isArray(items) ? items : []) {
    const name = item && typeof item === 'object' ? fields.map(field => item[field]).find(Boolean) : item;
    if (name) names.push(String(name));
  }
  return names;
}

const parseTrendX = payload => trendNames(payload, 'trends', ['name', 'query']);

function parseTrendGoogle(xmlText) {
  const titles = [];
  const re = /<item\b[\s\S]*?<title[^>]*>([\s\S]*?)<\/title>/gi;
  let match;
  while ((match = re.exec(String(xmlText || '')))) {
    const title = match[1].replace(/<!\[CDATA\[([\s\S]*?)\]\]>/g, '$1')
      .replace(/&amp;/g, '&').replace(/&lt;/g, '<').replace(/&gt;/g, '>')
      .replace(/&quot;/g, '"').replace(/&#39;|&apos;/g, "'").trim();
    if (title) titles.push(title);
  }
  return titles;
}

const parseTrendNewsApi = payload => trendNames(payload, 'articles', ['title'])
  .map(title => title.replace(/\s+[-–—|]\s+[^-–—|]{1,40}$/, '').trim())
  .filter(title => title && title !== '[Removed]');

function parseTrendLemmy(payload) {
  const posts = payload && Array.isArray(payload.posts) ? payload.posts : [];
  const titles = [];
  for (const item of posts) {
    const title = item && item.post && typeof item.post === 'object' ? item.post.name : '';
    if (title) titles.push(String(title));
  }
  return titles;
}

const parseTrendSpaceflight = payload => trendNames(payload, 'results', ['title']);
const parseTrendBluesky = payload => trendNames(payload, 'topics', ['topic', 'displayName', 'name']);
const parseTrendMastodon = payload => trendNames(payload, 'tags', ['name', 'displayName']);

function parseTrendWikipedia(payload) {
  const items = payload && Array.isArray(payload.items) ? payload.items : [];
  const articles = items.length && items[0] && Array.isArray(items[0].articles) ? items[0].articles : [];
  const titles = [];
  for (const article of articles) {
    if (!article || typeof article !== 'object') continue;
    const title = String(article.article || article.title || '').trim();
    if (!title) continue;
    const low = title.toLowerCase();
    if (low === 'main_page' || /^(special:|wikipedia:|file:|portal:|help:|talk:)/.test(low)) continue;
    titles.push(title.replace(/_/g, ' '));
  }
  return titles;
}

async function fetchTrendSource(source, env) {
  const geo = String(env.TRENDS_GEO || 'US').trim().toUpperCase() || 'US';
  if (source === 'x') return parseTrendX(await fetchTrendJson('https://api.fxtwitter.com/2/trends?type=trending&count=20'));
  if (source === 'google') return parseTrendGoogle(await fetchTrendText('https://trends.google.com/trending/rss?geo=' + encodeURIComponent(geo)));
  if (source === 'newsapi') {
    const key = (env.NEWSAPI_KEY || '').trim();
    if (!key) return [];
    const country = /^[a-z]{2}$/.test(geo.toLowerCase()) ? geo.toLowerCase() : 'us';
    return parseTrendNewsApi(await fetchTrendJson(
      'https://newsapi.org/v2/top-headlines?country=' + country + '&pageSize=30',
      {'X-Api-Key': key}
    ));
  }
  if (source === 'bluesky') return parseTrendBluesky(await fetchTrendJson('https://public.api.bsky.app/xrpc/app.bsky.unspecced.getTrendingTopics'));
  if (source === 'mastodon') return parseTrendMastodon(await fetchTrendJson('https://mastodon.social/api/v1/trends/tags?limit=10'));
  if (source === 'wikipedia') {
    const day = new Date(Date.now() - 86400000).toISOString().slice(0, 10).replace(/-/g, '/');
    return parseTrendWikipedia(await fetchTrendJson('https://wikimedia.org/api/rest_v1/metrics/pageviews/top/en.wikipedia/all-access/' + day));
  }
  if (source === 'hackernews') {
    const ids = await fetchTrendJson('https://hacker-news.firebaseio.com/v0/topstories.json');
    const top = (Array.isArray(ids) ? ids : []).slice(0, 6);
    const items = await Promise.allSettled(top.map(id =>
      fetchTrendJson('https://hacker-news.firebaseio.com/v0/item/' + encodeURIComponent(id) + '.json')
    ));
    return items
      .map(result => result.status === 'fulfilled' && result.value && typeof result.value.title === 'string' ? result.value.title : '')
      .filter(Boolean);
  }
  if (source === 'lemmy') return parseTrendLemmy(await fetchTrendJson('https://lemmy.world/api/v3/post/list?type=Local&sort=TopDay&limit=10'));
  if (source === 'spaceflight') return parseTrendSpaceflight(await fetchTrendJson('https://api.spaceflightnewsapi.net/v4/articles/?limit=10'));
  return [];
}

async function collectTrendSources(env) {
  const results = await Promise.allSettled(
    TRENDING_SOURCES.map(source => fetchTrendSource(source, env))
  );
  const groups = {};
  TRENDING_SOURCES.forEach((source, index) => {
    const value = results[index];
    groups[source] = value.status === 'fulfilled' && Array.isArray(value.value)
      ? value.value.map(item => String(item || '').trim()).filter(Boolean)
      : [];
  });
  return groups;
}

function selectTrendTopics(groups) {
  const queues = {};
  for (const source of TRENDING_SOURCES) queues[source] = Array.isArray(groups[source]) ? groups[source].slice(0, 20) : [];
  const topics = [];
  const seen = new Set();
  while (topics.length < TRENDING_LIMIT && TRENDING_SOURCES.some(source => queues[source].length)) {
    for (const source of TRENDING_SOURCES) {
      if (topics.length >= TRENDING_LIMIT) break;
      if (!queues[source].length) continue;
      const query = cleanTrendQuery(queues[source].shift());
      const key = query.toLowerCase();
      if (!query || seen.has(key)) continue;
      seen.add(key);
      topics.push({query, label: query, source});
    }
  }
  if (topics.length < TRENDING_MIN) {
    for (const raw of TRENDING_FALLBACK) {
      const query = cleanTrendQuery(raw);
      const key = query.toLowerCase();
      if (!query || seen.has(key)) continue;
      seen.add(key);
      topics.push({query, label: query, source: 'index'});
      if (topics.length >= TRENDING_MIN) break;
    }
  }
  return topics.slice(0, TRENDING_LIMIT);
}

async function buildTrendingPayload(env) {
  const now = new Date();
  const groups = await collectTrendSources(env);
  const topics = selectTrendTopics(groups);
  return {
    updated_at: now.toISOString().replace(/\.\d{3}Z$/, '+00:00'),
    date: now.toISOString().slice(0, 10),
    topics,
  };
}

export class TrendingStore {
  constructor(state, env) {
    this.state = state;
    this.env = env;
  }

  async fetch(request) {
    const headers = {'Content-Type': 'application/json; charset=utf-8'};
    if (request.method === 'POST') {
      let payload;
      try {
        payload = await request.json();
      } catch {
        payload = null;
      }
      if (!payload || !Array.isArray(payload.topics) || !payload.topics.length) {
        return new Response(JSON.stringify({error: 'Invalid trending payload.'}), {status: 400, headers});
      }
      await this.state.storage.put('trending', payload);
      return new Response(JSON.stringify({saved: true}), {status: 200, headers});
    }
    if (request.method === 'GET') {
      const stored = await this.state.storage.get('trending');
      return new Response(JSON.stringify(stored || null), {status: 200, headers});
    }
    return new Response(JSON.stringify({error: 'Method not allowed.'}), {status: 405, headers});
  }
}

function trendingStoreStub(env) {
  const binding = env.TRENDING_STORE;
  if (!binding || typeof binding.idFromName !== 'function' || typeof binding.get !== 'function') return null;
  try {
    return binding.get(binding.idFromName('global'));
  } catch {
    return null;
  }
}

async function readStoredTrending(env) {
  const stub = trendingStoreStub(env);
  if (!stub) return null;
  try {
    const response = await stub.fetch('https://trending.internal/trending', {method: 'GET'});
    if (!response.ok) return null;
    const data = await response.json();
    return data && Array.isArray(data.topics) && data.topics.length ? data : null;
  } catch {
    return null;
  }
}

async function storeTrending(env, payload) {
  const stub = trendingStoreStub(env);
  if (!stub) return false;
  try {
    const response = await stub.fetch('https://trending.internal/trending', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(payload),
    });
    return response.ok;
  } catch {
    return false;
  }
}

async function refreshTrending(env, requireStore = false) {
  const payload = await buildTrendingPayload(env);
  if (!payload.topics.length) throw new Error('Trending topics are empty.');
  const stored = await storeTrending(env, payload);
  if (requireStore && !stored) throw new Error('Trending store unavailable.');
  return payload;
}

export default {
  async fetch(request, env, ctx) {
    if (request.method === 'OPTIONS') return new Response(null, {status: 204, headers: CORS_HEADERS});
    const url = new URL(request.url);
    if (request.method === 'POST' && url.pathname === '/api/image') {
      let payload;
      try { payload = await request.json(); } catch { payload = null; }
      const image = parseImageDataUrl(payload && payload.image);
      if (!image) return json({error: 'Invalid image.'}, 400);
      if (!(env.GEMINI_API_KEY || '').trim()) return json({error: 'Image search unavailable.'}, 502);
      const limit = await checkRateLimit(env, request, 'image');
      if (limit === 'limited') {
        return json({error: 'Too many requests. Try again later.'}, 429, {
          'Retry-After': RETRY_AFTER_SECONDS,
          'Cache-Control': 'no-store',
        });
      }
      if (limit !== 'allowed') {
        return json({error: 'Image search rate limit unavailable.'}, 503, {
          'Retry-After': RETRY_AFTER_SECONDS,
          'Cache-Control': 'no-store',
        });
      }
      const daily = await consumeDailyBudget(env);
      if (daily.status === 'limited') {
        return json({error: 'Daily image search limit reached. Try again tomorrow.'}, 429, {
          'Retry-After': String(daily.retryAfter || RETRY_AFTER_SECONDS),
          'Cache-Control': 'no-store',
        });
      }
      if (daily.status !== 'allowed') {
        return json({error: 'Image search daily budget unavailable.'}, 503, {
          'Retry-After': RETRY_AFTER_SECONDS,
          'Cache-Control': 'no-store',
        });
      }
      try {
        const entry = await askGemini(buildImagePrompt(), env, image);
        const answer = buildImageAnswer(entry);
        if (!answer) return json({error: 'Image search unavailable.'}, 502);
        if (answer.query) {
          const searxImages = await searxngImageSearch(answer.query, env);
          const wikiImages = await wikipediaImageSearch(answer.query);
          const seen = new Set();
          const images = [];
          for (const item of [...searxImages, ...wikiImages]) {
            const key = item.image || item.url;
            if (seen.has(key)) continue;
            seen.add(key);
            images.push(item);
            if (images.length >= 12) break;
          }
          if (images.length) answer.images = images;
        }
        return json({answer}, 200, {'Cache-Control': 'no-store'});
      } catch {
        return json({error: 'Image search unavailable.'}, 502);
      }
    }
    if ((request.method === 'POST' || request.method === 'GET') && url.pathname === '/api/prim') {
      let payload;
      if (request.method === 'POST') {
        try { payload = await request.json(); } catch { payload = null; }
      } else {
        payload = {q: url.searchParams.get('q') || '', context: []};
      }
      const question = String(payload && payload.q || '').trim().slice(0, 500);
      if (!question) return json({error: 'Missing question.'}, 400);
      if (question.toLowerCase() === 'hi') {
        return json({answer: {text: 'Hi there, I am prim. What can I do for you?', citations: [], kind: 'ai', label: 'prim', note: 'Answered by prim. Check the cited pages.'}}, 200, {'Cache-Control': 'public, max-age=86400'});
      }
      const cacheStore = typeof caches !== 'undefined' && caches.default ? caches.default : null;
      const cacheKey = new Request('https://prism-cache/prim?q=' + encodeURIComponent(question), {method: 'GET'});
      if (cacheStore) {
        try {
          const cached = await cacheStore.match(cacheKey);
          if (cached) return cached;
        } catch {}
      }
      if (!(env.GEMINI_API_KEY || '').trim()) return json({error: 'AI answer unavailable.'}, 502);
      const context = cleanPrimContext(payload && payload.context);
      const limit = await checkRateLimit(env, request, 'prim');
      if (limit === 'limited') {
        return json({error: 'Too many requests. Try again later.'}, 429, {
          'Retry-After': RETRY_AFTER_SECONDS,
          'Cache-Control': 'no-store',
        });
      }
      if (limit !== 'allowed') {
        return json({error: 'AI answer rate limit unavailable.'}, 503, {
          'Retry-After': RETRY_AFTER_SECONDS,
          'Cache-Control': 'no-store',
        });
      }
      const daily = await consumeDailyBudget(env);
      if (daily.status === 'limited') {
        return json({error: 'Daily AI answer limit reached. Try again tomorrow.'}, 429, {
          'Retry-After': String(daily.retryAfter || RETRY_AFTER_SECONDS),
          'Cache-Control': 'no-store',
        });
      }
      if (daily.status !== 'allowed') {
        return json({error: 'AI answer daily budget unavailable.'}, 503, {
          'Retry-After': RETRY_AFTER_SECONDS,
          'Cache-Control': 'no-store',
        });
      }
      try {
        const entry = await askGemini(buildPrimPrompt(question, context), env);
        const answer = buildPrimAnswer(entry, context);
        if (!answer) return json({error: 'AI answer unavailable.'}, 502);
        const response = json({answer}, 200, {'Cache-Control': 'public, max-age=86400'});
        if (cacheStore) {
          try {
            const put = cacheStore.put(cacheKey, response.clone()).catch(() => {});
            if (ctx && typeof ctx.waitUntil === 'function') ctx.waitUntil(put);
          } catch {}
        }
        return response;
      } catch {
        return json({error: 'AI answer unavailable.'}, 502);
      }
    }
    if (request.method === 'POST' && url.pathname === '/api/overview') {
      let payload;
      try { payload = await request.json(); } catch { payload = null; }
      const query = String(payload && payload.query || '').trim().slice(0, 400);
      if (!query) return json({error: 'Missing query.'}, 400);
      const sources = cleanOverviewSources(payload && payload.sources);
      const cacheStore = typeof caches !== 'undefined' && caches.default ? caches.default : null;
      const sourceKey = sources.map(item => item.url).join('|').slice(0, 400);
      const cacheKey = new Request('https://prism-cache/overview?q=' + encodeURIComponent(query)
        + '&s=' + encodeURIComponent(sourceKey), {method: 'GET'});
      if (cacheStore) {
        try {
          const cached = await cacheStore.match(cacheKey);
          if (cached) return cached;
        } catch {}
      }
      if (!(env.GEMINI_API_KEY || '').trim()) return json({error: 'AI Overview unavailable.'}, 502);
      const limit = await checkRateLimit(env, request, 'overview');
      if (limit === 'limited') {
        return json({error: 'Too many requests. Try again later.'}, 429, {
          'Retry-After': RETRY_AFTER_SECONDS,
          'Cache-Control': 'no-store',
        });
      }
      if (limit !== 'allowed') {
        return json({error: 'AI Overview rate limit unavailable.'}, 503, {
          'Retry-After': RETRY_AFTER_SECONDS,
          'Cache-Control': 'no-store',
        });
      }
      const daily = await consumeDailyBudget(env);
      if (daily.status === 'limited') {
        return json({error: 'Daily AI limit reached. Try again tomorrow.'}, 429, {
          'Retry-After': String(daily.retryAfter || RETRY_AFTER_SECONDS),
          'Cache-Control': 'no-store',
        });
      }
      if (daily.status !== 'allowed') {
        return json({error: 'AI Overview daily budget unavailable.'}, 503, {
          'Retry-After': RETRY_AFTER_SECONDS,
          'Cache-Control': 'no-store',
        });
      }
      try {
        const entry = await askGemini(buildOverviewPrompt(query, sources), env, null, 4500);
        const overview = buildOverviewEntry(query, entry, sources);
        if (!overview) return json({error: 'AI Overview unavailable.'}, 502);
        const response = json({overview}, 200, {'Cache-Control': 'public, max-age=3600'});
        if (cacheStore) {
          try {
            const put = cacheStore.put(cacheKey, response.clone()).catch(() => {});
            if (ctx && typeof ctx.waitUntil === 'function') ctx.waitUntil(put);
          } catch {}
        }
        return response;
      } catch {
        return json({error: 'AI Overview unavailable.'}, 502);
      }
    }
    if (request.method === 'POST' && url.pathname === '/api/ai-overview/followup') {
      let payload;
      try { payload = await request.json(); } catch { payload = null; }
      const question = String(payload && payload.question || '').trim().slice(0, 500);
      if (!question) return json({ok: false, error: 'Missing question.'}, 400);
      const query = String(payload && payload.query || '').trim().slice(0, 400);
      const summary = String(payload && payload.summary || '').slice(0, 2000);
      const rawSources = Array.isArray(payload && payload.sources) ? payload.sources : [];
      const cleanSources = [];
      const seen = new Set();
      for (const raw of rawSources) {
        if (!raw || typeof raw !== 'object') continue;
        const rawUrl = String(raw.url || '').trim();
        if (!/^https?:\/\//i.test(rawUrl)) continue;
        if (seen.has(rawUrl)) continue;
        seen.add(rawUrl);
        let domain = String(raw.domain || '').trim().slice(0, 120);
        let title = String(raw.title || '').trim().slice(0, 240);
        try {
          const parsedUrl = new URL(rawUrl);
          if (!domain) domain = parsedUrl.hostname;
          if (!title) title = parsedUrl.hostname;
        } catch {}
        cleanSources.push({
          id: cleanSources.length + 1,
          title: title || 'Source',
          url: rawUrl.slice(0, 500),
          domain: domain || '',
          snippet: String(raw.snippet || '').trim().slice(0, 500),
        });
        if (cleanSources.length >= 8) break;
      }
      if (!(env.GEMINI_API_KEY || '').trim()) {
        return json({ok: false, error: 'AI Overview follow-up needs GEMINI_API_KEY.'}, 502);
      }
      const limit = await checkRateLimit(env, request, 'followup');
      if (limit === 'limited') {
        return json({ok: false, error: 'Too many requests. Try again later.'}, 429, {
          'Retry-After': RETRY_AFTER_SECONDS,
          'Cache-Control': 'no-store',
        });
      }
      const daily = await consumeDailyBudget(env);
      if (daily.status === 'limited') {
        return json({ok: false, error: 'Daily AI limit reached. Try again tomorrow.'}, 429, {
          'Retry-After': String(daily.retryAfter || RETRY_AFTER_SECONDS),
          'Cache-Control': 'no-store',
        });
      }
      try {
        let prompt;
        if (cleanSources.length) {
          const blocks = cleanSources.map(source =>
            `[${source.id}] ${source.title}\nURL: ${source.url}\nExcerpt: ${source.snippet}`
          ).join('\n');
          prompt = (
            'You answer follow-up questions for Prism Search AI Overview. Use only the original ' +
            'query, overview summary and numbered sources below. Do not invent facts. If the ' +
            'sources do not answer the question, say so clearly. Give a concise answer in 2 to 4 ' +
            'short sentences or short bullets. Put inline citation markers like [1] or [2] after ' +
            'every factual claim, using only source numbers that exist below. ' +
            'Return only JSON: {"answer":"...","used_source_ids":[1,2]}.\n\n' +
            `Original query: ${JSON.stringify(query)}\n` +
            `Overview summary: ${JSON.stringify(summary.slice(0, 1200))}\n\n` +
            `Sources:\n${blocks}\n\n` +
            `Follow-up question: ${JSON.stringify(question)}`
          );
        } else {
          prompt = (
            'You answer follow-up questions in the Prism Search AI Overview chat. No indexed ' +
            'pages or grounded sources were found for the original query, so answer from your ' +
            'general knowledge. Use the original query and overview summary below. If you are ' +
            'not sure or the topic is recent, say so clearly. Do not invent facts, statistics, ' +
            'dates, names or URLs. Do not include links or citation markers like [1]. Give a ' +
            'concise answer in 2 to 4 short sentences or short bullets. ' +
            'Return only JSON: {"answer":"...","used_source_ids":[]}.\n\n' +
            `Original query: ${JSON.stringify(query)}\n` +
            `Overview summary: ${JSON.stringify(summary.slice(0, 1200))}\n\n` +
            `Follow-up question: ${JSON.stringify(question)}`
          );
        }
        const entry = await askGemini(prompt, env, null, 1200);
        const rawAnswer = (entry && typeof entry.answer === 'string')
          ? entry.answer
          : (typeof entry === 'string' ? entry : '');
        let answerText = String(rawAnswer || '').trim().slice(0, 1200);
        answerText = answerText.replace(/\[(\d{1,2}(?:\s*,\s*\d{1,2})*)\]/g, (match, digits) => {
          const ids = digits.split(',').map(item => Number(item.trim())).filter(id => id >= 1 && id <= cleanSources.length);
          if (!ids.length) return '';
          return ids.map(id => `[${id}]`).join(' ');
        });
        if (cleanSources.length && !/\[\d/.test(answerText)) {
          answerText = answerText.trim() + ' [1]';
        }
        if (!answerText) return json({ok: false, error: 'Follow-up is unavailable right now.'}, 502);
        const usedIds = new Set();
        for (const match of answerText.matchAll(/\[(\d{1,2}(?:\s*,\s*\d{1,2})*)\]/g)) {
          for (const part of match[1].split(',')) {
            const number = Number(part.trim());
            if (number >= 1 && number <= cleanSources.length) usedIds.add(number);
          }
        }
        if (entry && Array.isArray(entry.used_source_ids)) {
          for (const rawId of entry.used_source_ids) {
            const number = Number(rawId);
            if (number >= 1 && number <= cleanSources.length) usedIds.add(number);
          }
        }
        if (cleanSources.length && usedIds.size === 0) usedIds.add(1);
        const citations = cleanSources
          .filter(source => usedIds.has(source.id))
          .map(source => ({
            id: source.id,
            marker: `[${source.id}]`,
            title: source.title,
            url: source.url,
            domain: source.domain,
            snippet: source.snippet,
          }));
        const answer = {
          text: answerText,
          kind: 'ai_overview_followup',
          label: 'Follow-up',
          sources: citations,
          citations: citations,
          note: cleanSources.length
            ? 'Uses the same retrieved sources as the AI Overview. Check the cited pages.'
            : 'Answered by AI from general knowledge. Check important facts.',
        };
        return json({ok: true, answer}, 200, {'Cache-Control': 'no-store'});
      } catch {
        return json({ok: false, error: 'Follow-up is unavailable right now.'}, 502);
      }
    }
    if (url.pathname === '/api/image') return json({error: 'Method not allowed.'}, 405);
    if (request.method !== 'GET') return json({error: 'Method not allowed.'}, 405);
    if (url.pathname === '/health') {
      return json({status: 'ok', timestamp: new Date().toISOString(), version: '1'}, 200, {'Cache-Control': 'no-store'});
    }
    if (url.pathname === '/api/trending') {
      const stored = await readStoredTrending(env);
      if (stored) return json(stored, 200, {'Cache-Control': 'public, max-age=300'});
      try {
        const payload = await refreshTrending(env);
        return json(payload, 200, {'Cache-Control': 'public, max-age=300'});
      } catch {
        return json({error: 'Trending unavailable.'}, 502, {'Cache-Control': 'no-store'});
      }
    }
    if (url.pathname === '/api/reddit') {
      const query = String(url.searchParams.get('q') || '').trim().slice(0, 300);
      const limitRaw = Number.parseInt(url.searchParams.get('limit') || '10', 10);
      const limit = Number.isFinite(limitRaw) ? Math.max(1, Math.min(limitRaw, 25)) : 10;
      if (!query) return json({docs: [], results: []}, 200);
      const clientId = (env.REDDIT_CLIENT_ID || '').trim();
      const clientSecret = (env.REDDIT_CLIENT_SECRET || '').trim();
      if (!clientId || !clientSecret) {
        return json({docs: [], results: []}, 200, {'Cache-Control': 'no-store'});
      }
      try {
        const token = await redditAccessToken(clientId, clientSecret);
        if (!token) return json({docs: [], results: []}, 200, {'Cache-Control': 'no-store'});
        const searchUrl = 'https://oauth.reddit.com/search?q=' + encodeURIComponent(query)
          + '&limit=' + limit + '&sort=relevance&raw_json=1';
        const response = await fetch(searchUrl, {
          headers: {
            'Authorization': 'Bearer ' + token,
            'User-Agent': 'PrismSearch/2.0 (by /u/prismsearch)',
            'Accept': 'application/json',
          },
          signal: AbortSignal.timeout(12000),
        });
        if (!response.ok) return json({docs: [], results: []}, 200, {'Cache-Control': 'no-store'});
        const payload = await response.json();
        const children = payload?.data?.children || [];
        const docs = [];
        for (const child of children) {
          const data = child?.data;
          if (!data || typeof data !== 'object') continue;
          const permalink = String(data.permalink || '').trim();
          const postUrl = permalink ? 'https://www.reddit.com' + permalink : String(data.url || '').trim();
          if (!postUrl) continue;
          const title = String(data.title || '').trim() || postUrl;
          const description = String(data.selftext || title).trim();
          const created = Number(data.created_utc);
          const published = Number.isFinite(created) && created > 0
            ? new Date(created * 1000).toISOString().slice(0, 10)
            : '';
          docs.push({
            url: postUrl,
            domain: 'reddit.com',
            title: title.slice(0, 300),
            description: description.slice(0, 700),
            published,
            provider: 'Reddit',
          });
        }
        return json({docs, results: docs}, 200, {'Cache-Control': 'no-store'});
      } catch {
        return json({docs: [], results: []}, 200, {'Cache-Control': 'no-store'});
      }
    }
    if (url.pathname === '/api/movie') {
      const title = String(url.searchParams.get('q') || '').trim().slice(0, 200);
      if (!title) return json({docs: [], answer: null}, 200);
      const apiKey = (env.TMDB_API_KEY || '').trim();
      if (!apiKey) return json({docs: [], answer: null}, 200, {'Cache-Control': 'no-store'});
      try {
        const searchUrl = 'https://api.themoviedb.org/3/search/movie?query=' + encodeURIComponent(title) + '&api_key=' + encodeURIComponent(apiKey);
        const searchResponse = await fetch(searchUrl, {signal: AbortSignal.timeout(12000)});
        if (!searchResponse.ok) return json({docs: [], answer: null}, 200, {'Cache-Control': 'no-store'});
        const searchPayload = await searchResponse.json();
        const results = Array.isArray(searchPayload && searchPayload.results) ? searchPayload.results : [];
        const first = results.length && typeof results[0] === 'object' ? results[0]
          : (searchPayload && searchPayload.id ? searchPayload : null);
        const movieId = first && first.id;
        if (!movieId) return json({docs: [], answer: null}, 200, {'Cache-Control': 'no-store'});
        const detailUrl = 'https://api.themoviedb.org/3/movie/' + encodeURIComponent(movieId)
          + '?append_to_response=videos,images,credits&api_key=' + encodeURIComponent(apiKey);
        const detailResponse = await fetch(detailUrl, {signal: AbortSignal.timeout(12000)});
        const detailPayload = detailResponse.ok ? await detailResponse.json() : {};
        const movie = (detailPayload && detailPayload.title) ? detailPayload : (first || {});
        const titleName = String(movie.title || title).trim();
        const overview = String(movie.overview || '').trim();
        const releaseDate = String(movie.release_date || '').trim();
        const rating = movie.vote_average;
        const posterPath = movie.poster_path;
        const posterUrl = posterPath ? 'https://image.tmdb.org/t/p/w500' + posterPath : '';
        const genres = Array.isArray(movie.genres) ? movie.genres.map(g => g && g.name).filter(Boolean) : [];
        const videos = movie.videos && Array.isArray(movie.videos.results) ? movie.videos.results : [];
        let trailer = null;
        for (const v of videos) {
          if (v && v.site === 'YouTube' && v.type === 'Trailer') { trailer = v; break; }
        }
        if (!trailer) {
          for (const v of videos) {
            if (v && v.site === 'YouTube') { trailer = v; break; }
          }
        }
        const trailerUrl = trailer && trailer.key ? 'https://www.youtube.com/watch?v=' + trailer.key : '';
        const cast = movie.credits && Array.isArray(movie.credits.cast) ? movie.credits.cast : [];
        const castNames = cast.slice(0, 5).map(c => c && c.name).filter(Boolean);
        const tmdbUrl = 'https://www.themoviedb.org/movie/' + movieId;
        const parts = [titleName];
        if (releaseDate) parts.push('(' + releaseDate.slice(0, 4) + ')');
        if (rating !== undefined && rating !== null) parts.push('Rating: ' + rating + '/10.');
        if (genres.length) parts.push('Genres: ' + genres.join(', ') + '.');
        if (overview) parts.push(overview);
        if (castNames.length) parts.push('Cast: ' + castNames.join(', ') + '.');
        const text = parts.join(' ').trim();
        const doc = {
          url: tmdbUrl, domain: 'themoviedb.org', title: titleName, description: text.slice(0, 700),
          published: releaseDate, fetched_at: new Date().toISOString(), provider: 'TMDB',
        };
        const answer = {
          text, kind: 'movie', label: 'Movie info',
          citations: [{title: titleName, url: tmdbUrl, domain: 'themoviedb.org'}],
          note: 'Movie details from TMDB. Extra data appended in one request.',
        };
        if (posterUrl) answer.poster = posterUrl;
        if (trailerUrl) answer.trailer = trailerUrl;
        return json({docs: [doc], answer}, 200, {'Cache-Control': 'public, max-age=3600'});
      } catch {
        return json({docs: [], answer: null}, 200, {'Cache-Control': 'no-store'});
      }
    }
    if (url.pathname !== '/api/dictionary') return json({error: 'Not found.'}, 404);

    const word = cleanWord(url.searchParams.get('word'));
    if (!word) return json({error: 'Invalid word.'}, 400);
    const rawLang = String(url.searchParams.get('lang') || '').toLowerCase();
    const language = /^[a-z]{2}$/.test(rawLang) ? rawLang : 'en';

    const cacheStore = typeof caches !== 'undefined' && caches.default ? caches.default : null;
    const cacheKey = new Request(
      url.origin + url.pathname + '?word=' + encodeURIComponent(word) + '&lang=' + language,
      {method: 'GET'}
    );
    if (cacheStore) {
      try {
        const cached = await cacheStore.match(cacheKey);
        if (cached) return cached;
      } catch {}
    }

    if (!(env.GEMINI_API_KEY || '').trim()) return json({error: 'AI dictionary unavailable.'}, 502);

    const limit = await checkRateLimit(env, request);
    if (limit === 'limited') {
      return json({error: 'Too many requests. Try again later.'}, 429, {
        'Retry-After': RETRY_AFTER_SECONDS,
        'Cache-Control': 'no-store',
      });
    }
    if (limit !== 'allowed') {
      return json({error: 'Dictionary rate limit unavailable.'}, 503, {
        'Retry-After': RETRY_AFTER_SECONDS,
        'Cache-Control': 'no-store',
      });
    }

    const daily = await consumeDailyBudget(env);
    if (daily.status === 'limited') {
      return json({error: 'Daily AI dictionary limit reached. Try again tomorrow.'}, 429, {
        'Retry-After': String(daily.retryAfter || RETRY_AFTER_SECONDS),
        'Cache-Control': 'no-store',
      });
    }
    if (daily.status !== 'allowed') {
      return json({error: 'Dictionary daily budget unavailable.'}, 503, {
        'Retry-After': RETRY_AFTER_SECONDS,
        'Cache-Control': 'no-store',
      });
    }

    try {
      const entry = await askGemini(buildPrompt(word, language), env);
      if (!entry) return json({error: 'AI dictionary unavailable.'}, 502);
      const response = json(entry, 200, {'Cache-Control': 'public, max-age=86400'});
      if (cacheStore) {
        try {
          const put = cacheStore.put(cacheKey, response.clone()).catch(() => {});
          if (ctx && typeof ctx.waitUntil === 'function') ctx.waitUntil(put);
        } catch {}
      }
      return response;
    } catch {
      return json({error: 'AI dictionary unavailable.'}, 502);
    }
  },
  async scheduled(event, env, ctx) {
    try {
      await refreshTrending(env, true);
    } catch (error) {
      const webhook = (env.ALERT_WEBHOOK_URL || '').trim();
      if (webhook) {
        try {
          await fetch(webhook, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({text: 'Prism worker cron failed: ' + String(error)})});
        } catch {}
      }
    }
  },
};
