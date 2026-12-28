/* prim: small trained model that answers questions in the browser (static-host fallback). */
(function () {
  'use strict';

  const PRIM_NOTE = 'Answered by prim, a small trained model built from the Prism Index. Check the cited page.';
  const PRIM_AI_URL = 'https://prism-dict.arefin-nabil-988.workers.dev/api/prim';
  const PRIM_CHAT = {
    'hi': 'Hello. Ask me about something in the Prism Index.',
    'hello': 'Hi. Ask me about something in the Prism Index.',
    'hey': 'Hi. Ask me about something in the Prism Index.',
    'thanks': 'You are welcome.',
    'thank you': 'You are welcome.',
    'bye': 'Goodbye.',
    'goodbye': 'Goodbye.',
    'who are you': 'I am prim, a small trained model built from the Prism Index.',
    'what are you': 'I am prim, a small trained model built from the Prism Index.',
    'how are you': 'I am doing well. Ask me a question.'
  };
  const has = (object, key) => Object.prototype.hasOwnProperty.call(object, key);
  const WORD_RE = /[a-z0-9]+/g;
  const CREATOR_RE = /\b(created|developed|designed|invented|founded|built|written|began working|was born)\b/;
  const PERSON_RE = /^[A-Z][a-z]+(?:\s+[A-Z][a-z]+)+/;
  const DEFINITION_RE = /\b(is|are|was|were|refers to|means|defined as|known as|consists of|process by which|created by|developed by|invented by|designed by|began working)\b/;
  const BOILERPLATE_RE = /^(it also|this article|this page|learn|in this article|read more|discover|explore|find|the following|the same site|click|sign up|subscribe)\b/;
  let modelPromise = null;

  const tokens = (text, stop) => (String(text || '').toLowerCase().match(WORD_RE) || []).filter(word => !stop.has(word));
  const sentences = text => String(text || '').replace(/\s+/g, ' ').trim()
    .split(/(?<=[.!?])\s+/).map(part => part.trim())
    .filter(part => part.length >= 30 && part.length <= 460);
  const body = doc => ((doc.description || '') + ' ' + (doc.text || '')).trim();
  const reply = text => ({text, citations: [], kind: 'ai', label: 'prim', note: PRIM_NOTE});

  async function loadModel() {
    if (!modelPromise) {
      modelPromise = (async () => {
        const response = await fetch('prim-model.json');
        if (!response.ok) throw new Error('prim model not found.');
        const data = await response.json();
        const binary = atob(data.quant.weights);
        const dim = data.dim;
        const scale = data.quant.scale;
        const emb = [];
        for (let i = 0; i < data.vocab.length; i++) {
          const row = [];
          for (let d = 0; d < dim; d++) {
            const byte = binary.charCodeAt(i * dim + d);
            row.push((byte > 127 ? byte - 256 : byte) * scale);
          }
          emb.push(row);
        }
        return {
          dim, emb, weights: data.weights,
          stoi: new Map(data.vocab.map((word, index) => [word, index])),
          stop: new Set(data.stop)
        };
      })();
    }
    return modelPromise;
  }

  function encode(text, model) {
    const ids = tokens(text, model.stop).map(word => model.stoi.get(word)).filter(id => id !== undefined);
    if (!ids.length) return null;
    const vec = new Array(model.dim).fill(0);
    for (const id of ids) {
      const row = model.emb[id];
      for (let d = 0; d < model.dim; d++) vec[d] += row[d];
    }
    return vec.map(value => value / ids.length);
  }

  function cosine(left, right) {
    if (!left || !right) return 0;
    let dot = 0, na = 0, nb = 0;
    for (let d = 0; d < left.length; d++) {
      dot += left[d] * right[d];
      na += left[d] * left[d];
      nb += right[d] * right[d];
    }
    if (!na || !nb) return 0;
    return dot / Math.sqrt(na * nb);
  }

  function features(question, sentence, doc, position, model, qVec, sVec) {
    const qTerms = tokens(question, model.stop);
    const sTerms = new Set(tokens(sentence, model.stop));
    const titleTerms = new Set(tokens(doc.title || '', model.stop));
    const lower = sentence.toLowerCase();
    const matched = qTerms.filter(term => sTerms.has(term));
    const qCount = Math.max(qTerms.length, 1);
    const overlap = matched.length / qCount;
    const titleOverlap = matched.filter(term => titleTerms.has(term)).length / qCount;
    const starts = qTerms.length && qTerms.some(term => lower.startsWith(term)) ? 1 : 0;
    const definition = DEFINITION_RE.test(lower) ? 1 : 0;
    const allTerms = qTerms.length && matched.length === qTerms.length ? 1 : 0;
    const boilerplate = BOILERPLATE_RE.test(lower) ? 1 : 0;
    const rawWords = String(question || '').toLowerCase().match(WORD_RE) || [];
    const isWho = rawWords.length && rawWords[0] === 'who';
    const whoAnswer = isWho && matched.length && (CREATOR_RE.test(lower) || PERSON_RE.test(sentence)) ? 1 : 0;
    return [
      1, overlap, titleOverlap, starts, definition, 1 / (1 + position),
      cosine(qVec, sVec), allTerms, boilerplate, Math.min(sentence.length, 300) / 300, whoAnswer
    ];
  }

  async function askPrimAI(query, docs) {
    try {
      const context = (docs || []).slice(0, 6).map(doc => ({
        title: String(doc.title || doc.url || ''),
        url: String(doc.url || ''),
        domain: String(doc.domain || ''),
        text: ((doc.snippet || doc.description || '') + ' ' + (doc.text || '')).trim().slice(0, 700)
      })).filter(item => /^https?:\/\//i.test(item.url));
      const response = await fetch(PRIM_AI_URL, {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({q: query, context})
      });
      if (!response.ok) return null;
      const data = await response.json();
      const answer = data && data.answer;
      return answer && typeof answer.text === 'string' && answer.text.trim() ? answer : null;
    } catch (error) {
      return null;
    }
  }

  async function prismStaticAsk(question) {
    const query = String(question || '').trim();
    if (!query) return reply('Ask me a question about a topic in the Prism Index.');
    const chatKey = query.toLowerCase().replace(/[?!.]+$/g, '').trim();
    if (has(PRIM_CHAT, chatKey)) return reply(PRIM_CHAT[chatKey]);
    try {
      const result = typeof window.prismStaticSearch === 'function'
        ? await window.prismStaticSearch(query, 8)
        : null;
      const docs = (result && (result.results || result.docs)) || [];
      const ai = await askPrimAI(query, docs);
      if (ai) return ai;
      if (!docs.length) return reply('I could not find anything about that in the Prism Index.');
      const model = await loadModel();
      const qVec = encode(query, model);
      let best = null;
      docs.slice(0, 6).forEach((doc, rank) => {
        sentences(body(doc)).slice(0, 14).forEach((sentence, position) => {
          const values = features(query, sentence, doc, position, model, qVec, encode(sentence, model));
          let score = 0.2 / (1 + rank);
          for (let j = 0; j < values.length; j++) score += model.weights[j] * values[j];
          if (!best || score > best.score) best = {score, sentence, doc};
        });
      });
      if (!best) {
        if (result && result.answer && result.answer.text) {
          return {...result.answer, kind: 'ai', label: 'prim', note: PRIM_NOTE};
        }
        return reply('I am not sure how to answer that. Try rephrasing the question.');
      }
      return {
        text: best.sentence,
        citations: [{title: best.doc.title || best.doc.url, url: best.doc.url, domain: best.doc.domain}],
        kind: 'ai', label: 'prim', note: PRIM_NOTE
      };
    } catch (error) {
      return null;
    }
  }

  window.prismStaticAsk = prismStaticAsk;
})();
