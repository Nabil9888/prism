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

async function askGemini(prompt, env, image = null) {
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
      temperature: 0.2,
      maxOutputTokens: 800,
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
          const images = await searxngImageSearch(answer.query, env);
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
    if (url.pathname === '/api/image') return json({error: 'Method not allowed.'}, 405);
    if (request.method !== 'GET') return json({error: 'Method not allowed.'}, 405);
    if (url.pathname === '/health') {
      return json({status: 'ok', timestamp: new Date().toISOString(), version: '1'}, 200, {'Cache-Control': 'no-store'});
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
      // placeholder for cron tasks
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
