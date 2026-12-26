const GEMINI_API_URL = 'https://generativelanguage.googleapis.com/v1beta/models/';
const DEFAULT_MODEL = 'gemini-3.1-flash-lite';
const ALLOWED_ORIGIN = 'https://nabil9888.github.io';
const WORD_RE = /^[\p{L}\p{M}'’\-\u200c\u200d]+$/u;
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

function json(data, status, headers = {}) {
  return new Response(JSON.stringify(data), {
    status,
    headers: {'Content-Type': 'application/json; charset=utf-8', ...CORS_HEADERS, ...headers},
  });
}

export default {
  async fetch(request, env, ctx) {
    if (request.method === 'OPTIONS') return new Response(null, {status: 204, headers: CORS_HEADERS});
    if (request.method !== 'GET') return json({error: 'Method not allowed.'}, 405);
    const url = new URL(request.url);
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
};
