const GEMINI_API_URL = 'https://generativelanguage.googleapis.com/v1beta/models/';
const DEFAULT_MODEL = 'gemini-3.1-flash-lite';
const ALLOWED_ORIGIN = 'https://nabil9888.github.io';
const WORD_RE = /^[\p{L}\p{M}'’\-\u200c\u200d]+$/u;
const RETRY_AFTER_SECONDS = '60';
const DEFAULT_DAILY_LIMIT = 200;
const CORS_HEADERS = {
  'Access-Control-Allow-Origin': ALLOWED_ORIGIN,
  'Access-Control-Allow-Methods': 'GET, OPTIONS',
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

async function askGemini(prompt, env) {
  const key = (env.GEMINI_API_KEY || '').trim();
  if (!key) return null;
  const model = (env.GEMINI_MODEL || DEFAULT_MODEL).trim() || DEFAULT_MODEL;
  const response = await fetch(GEMINI_API_URL + encodeURIComponent(model) + ':generateContent', {
    method: 'POST',
    headers: {'Content-Type': 'application/json', 'x-goog-api-key': key},
    body: JSON.stringify({
      contents: [{parts: [{text: prompt}]}],
      generationConfig: {
        responseMimeType: 'application/json',
        temperature: 0.2,
        maxOutputTokens: 800,
        thinkingConfig: {thinkingBudget: 0},
      },
    }),
    signal: AbortSignal.timeout(12000),
  });
  if (!response.ok) return null;
  const payload = await response.json();
  const parts = payload?.candidates?.[0]?.content?.parts || [];
  const entry = JSON.parse(parts.map(part => part?.text || '').join(''));
  return entry && typeof entry === 'object' && !Array.isArray(entry) ? entry : null;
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

async function checkRateLimit(env, request) {
  const ipLimiter = env.DICTIONARY_IP_LIMITER;
  const globalLimiter = env.DICTIONARY_GLOBAL_LIMITER;
  if (!ipLimiter || typeof ipLimiter.limit !== 'function' || !globalLimiter || typeof globalLimiter.limit !== 'function') {
    return 'unavailable';
  }
  try {
    const ipResult = await ipLimiter.limit({key: 'dictionary:ip:' + clientIp(request)});
    if (!ipResult || !ipResult.success) return 'limited';
    const globalResult = await globalLimiter.limit({key: 'dictionary:global'});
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
    if (request.method !== 'GET') return json({error: 'Method not allowed.'}, 405);
    const url = new URL(request.url);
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
