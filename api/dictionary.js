const GEMINI_API_URL = 'https://generativelanguage.googleapis.com/v1beta/models/';
const DEFAULT_MODEL = 'gemini-3.1-flash-lite';
const ALLOWED_ORIGIN = 'https://nabil9888.github.io';
const WORD_RE = /^[\p{L}\p{M}'’\-\u200c\u200d]+$/u;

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
    'Give at most 4 parts of speech, 4 definitions each, and 8 synonyms and antonyms each.'
  );
}

async function askGemini(prompt) {
  const key = (process.env.GEMINI_API_KEY || '').trim();
  if (!key) return null;
  const model = (process.env.GEMINI_MODEL || DEFAULT_MODEL).trim() || DEFAULT_MODEL;
  const response = await fetch(GEMINI_API_URL + encodeURIComponent(model) + ':generateContent', {
    method: 'POST',
    headers: {'Content-Type': 'application/json', 'x-goog-api-key': key},
    body: JSON.stringify({
      contents: [{parts: [{text: prompt}]}],
      generationConfig: {responseMimeType: 'application/json', temperature: 0.2, maxOutputTokens: 1200},
    }),
    signal: AbortSignal.timeout(12000),
  });
  if (!response.ok) return null;
  const payload = await response.json();
  const parts = payload?.candidates?.[0]?.content?.parts || [];
  const entry = JSON.parse(parts.map(part => part?.text || '').join(''));
  return entry && typeof entry === 'object' && !Array.isArray(entry) ? entry : null;
}

module.exports = async function handler(request, response) {
  response.setHeader('Access-Control-Allow-Origin', ALLOWED_ORIGIN);
  response.setHeader('Access-Control-Allow-Methods', 'GET, OPTIONS');
  response.setHeader('Access-Control-Allow-Headers', 'Accept, Content-Type');
  response.setHeader('Vary', 'Origin');
  if (request.method === 'OPTIONS') return response.status(204).end();
  if (request.method !== 'GET') return response.status(405).json({error: 'Method not allowed.'});

  const word = cleanWord(request.query.word);
  if (!word) return response.status(400).json({error: 'Invalid word.'});
  const rawLang = String(request.query.lang || '').toLowerCase();
  const language = /^[a-z]{2}$/.test(rawLang) ? rawLang : 'en';
  try {
    const entry = await askGemini(buildPrompt(word, language));
    if (!entry) return response.status(502).json({error: 'AI dictionary unavailable.'});
    response.setHeader('Cache-Control', 'private, max-age=3600');
    return response.status(200).json(entry);
  } catch {
    return response.status(502).json({error: 'AI dictionary unavailable.'});
  }
};
