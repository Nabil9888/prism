#!/usr/bin/env python3
"""prim: a small trained model built from scratch for Prism.

prim answers questions from the Prism Index in two trained steps:

1. Word embeddings. Each word gets a small vector. Training pulls the
   embedding of a page title toward the sentences on that page, and pushes
   it away from sentences on other pages (contrastive hinge loss).
2. A sentence scorer. A logistic regression model learns to rank answer
   sentences with 11 hand-made features (query overlap, title overlap,
   definition pattern, position, page rank, embedding similarity, ...).
   The first sentence of each page description is the positive example.

Both parts are trained on the Prism Index only. The Python standard library
is the only dependency. The trained model is stored in prim-model.json next
to this file. Rebuild it with:

    python3 prim.py --train
"""
from __future__ import annotations

import base64
import json
import math
import random
import re
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
INDEX_PATH = ROOT / "prism-index.json"
MODEL_PATH = ROOT / "prim-model.json"

MODEL_VERSION = 4
DIM = 16            # embedding size
VOCAB_SIZE = 1400   # most frequent words kept in the vocabulary
EMBED_EPOCHS = 8
EMBED_LR = 0.12
MARGIN = 0.25
RERANK_EPOCHS = 40
RERANK_LR = 0.5
SEED = 7

FEATURE_COUNT = 11
FEATURE_NAMES = [
    "bias", "q_overlap", "title_overlap", "starts", "definition",
    "position", "cosine", "all_terms", "boilerplate", "length", "who_answer",
]
# Minimum useful sign for each feature: a trained weight never flips these.
WEIGHT_FLOORS = {
    1: 0.8, 2: 0.9, 3: 0.2, 4: 0.2, 6: 0.1, 7: 1.0, 10: 0.5,
}
WEIGHT_CEILINGS = {8: -0.3}

NOTE = "Answered by prim, a small trained model built from the Prism Index. Check the cited page."

STOP_WORDS = {
    "a", "an", "and", "are", "as", "at", "be", "best", "by", "can", "do", "does", "for", "from",
    "how", "i", "in", "is", "it", "me", "my", "of", "on", "or", "please", "tell", "that", "the",
    "their", "this", "to", "top", "was", "what", "when", "where", "which", "who", "whom", "why",
    "will", "with", "would", "you", "your", "about", "above", "after", "again", "also", "any",
    "before", "below", "between", "down", "during", "each", "every", "here", "into", "just", "more",
    "most", "not", "off", "out", "over", "some", "than", "then", "there", "through", "under", "up",
    "very",
}

WORD_RE = re.compile(r"[a-z0-9]+")
SENTENCE_RE = re.compile(r"(?<=[.!?])\s+")
DEFINITION_RE = re.compile(
    r"\b(is|are|was|were|refers to|means|defined as|known as|consists of|process by which|"
    r"created by|developed by|invented by|designed by|began working)\b"
)
BOILERPLATE_RE = re.compile(
    r"^(it also|this article|this page|learn|in this article|read more|discover|explore|find|"
    r"the following|the same site|click|sign up|subscribe)\b"
)
CREATOR_RE = re.compile(
    r"\b(created|developed|designed|invented|founded|built|written|began working|was born)\b"
)
PERSON_RE = re.compile(r"^[A-Z][a-z]+(?:\s+[A-Z][a-z]+)+")

CHAT_REPLIES = {
    "hi": "Hello. Ask me about something in the Prism Index.",
    "hello": "Hi. Ask me about something in the Prism Index.",
    "hey": "Hi. Ask me about something in the Prism Index.",
    "thanks": "You are welcome.",
    "thank you": "You are welcome.",
    "bye": "Goodbye.",
    "goodbye": "Goodbye.",
    "who are you": "I am prim, a small trained model built from the Prism Index.",
    "what are you": "I am prim, a small trained model built from the Prism Index.",
    "how are you": "I am doing well. Ask me a question.",
}


def tokens(text: str) -> list[str]:
    """Lowercase word tokens without stop words. Shared with the browser copy."""
    return [word for word in WORD_RE.findall((text or "").lower()) if word not in STOP_WORDS]


def split_sentences(text: str) -> list[str]:
    """Split text into readable sentences (30 to 460 characters)."""
    clean = re.sub(r"\s+", " ", text or "").strip()
    out = []
    for part in SENTENCE_RE.split(clean):
        part = part.strip()
        if 30 <= len(part) <= 460:
            out.append(part)
    return out


def doc_body(doc: dict) -> str:
    return ((doc.get("description") or "") + " " + (doc.get("text") or "")).strip()


# ---------------------------------------------------------------- embeddings

def _encode(ids: list[int], emb: list[list[float]]) -> list[float]:
    dim = len(emb[0])
    vec = [0.0] * dim
    for idx in ids:
        row = emb[idx]
        for d in range(dim):
            vec[d] += row[d]
    inv = 1.0 / len(ids)
    return [value * inv for value in vec]


def _parts(a: list[float], b: list[float]):
    na = math.sqrt(sum(value * value for value in a))
    nb = math.sqrt(sum(value * value for value in b))
    if na == 0 or nb == 0:
        return None
    cos = sum(x * y for x, y in zip(a, b)) / (na * nb)
    return na, nb, cos


def _cos_gradients(a, b, na, nb, cos):
    grad_a = [(y / nb - cos * x / na) / na for x, y in zip(b, a)]
    grad_b = [(x / na - cos * y / nb) / nb for x, y in zip(a, b)]
    return grad_a, grad_b


def _update(emb, ids, grad, step):
    scale = step / len(ids)
    for idx in ids:
        row = emb[idx]
        for d in range(len(row)):
            row[d] += grad[d] * scale


def _quantize(emb: list[list[float]]) -> dict:
    """Store embeddings as int8 to keep the model file small."""
    max_abs = max((abs(value) for row in emb for value in row), default=1e-9) or 1e-9
    scale = max_abs / 127.0
    raw = bytearray()
    for row in emb:
        for value in row:
            q = int(round(value / scale))
            q = -127 if q < -127 else 127 if q > 127 else q
            raw.append(q & 0xFF)
    return {"scale": scale, "weights": base64.b64encode(bytes(raw)).decode("ascii")}


def _dequantize(quant: dict, vocab_size: int, dim: int) -> list[list[float]]:
    raw = base64.b64decode(quant["weights"])
    scale = float(quant["scale"])
    emb = []
    for i in range(vocab_size):
        chunk = raw[i * dim:(i + 1) * dim]
        emb.append([(byte - 256 if byte > 127 else byte) * scale for byte in chunk])
    return emb


def cosine(left: list[float] | None, right: list[float] | None) -> float:
    if left is None or right is None:
        return 0.0
    parts = _parts(left, right)
    return parts[2] if parts else 0.0


# ------------------------------------------------------------------ features

def sentence_features(question: str, sentence: str, doc: dict, rank: int,
                      position: int, q_vec: list[float] | None,
                      s_vec: list[float] | None) -> list[float]:
    """11 features for one candidate sentence. The browser copy matches this."""
    q_terms = tokens(question)
    s_terms = set(tokens(sentence))
    title_terms = set(tokens(doc.get("title") or ""))
    lower = sentence.lower()
    matched = [term for term in q_terms if term in s_terms]
    q_count = max(len(q_terms), 1)
    overlap = len(matched) / q_count
    title_overlap = sum(1 for term in matched if term in title_terms) / q_count
    starts = 1.0 if q_terms and lower.startswith(tuple(q_terms)) else 0.0
    definition = 1.0 if DEFINITION_RE.search(lower) else 0.0
    all_terms = 1.0 if q_terms and len(matched) == len(q_terms) else 0.0
    boilerplate = 1.0 if BOILERPLATE_RE.match(lower) else 0.0
    length = min(len(sentence), 300) / 300.0
    raw_words = WORD_RE.findall((question or "").lower())
    is_who = bool(raw_words) and raw_words[0] == "who"
    who_answer = 1.0 if is_who and matched and (CREATOR_RE.search(lower) or PERSON_RE.match(sentence)) else 0.0
    return [
        1.0,
        overlap,
        title_overlap,
        starts,
        definition,
        1.0 / (1.0 + position),
        cosine(q_vec, s_vec),
        all_terms,
        boilerplate,
        length,
        who_answer,
    ]


def _sigmoid(value: float) -> float:
    if value < -30:
        return 0.0
    if value > 30:
        return 1.0
    return 1.0 / (1.0 + math.exp(-value))


def _dot(left: list[float], right: list[float]) -> float:
    return sum(x * y for x, y in zip(left, right))


# ------------------------------------------------------------------ training

def _build_vocab(docs: list[dict]) -> list[str]:
    counts: dict[str, int] = {}
    for doc in docs:
        sentence_words = [tokens(sentence) for sentence in split_sentences(doc_body(doc))]
        sentence_words = [words for words in sentence_words if words]
        for word in tokens(doc.get("title") or ""):
            counts[word] = counts.get(word, 0) + 1
        for words in sentence_words[:6]:
            for word in words:
                counts[word] = counts.get(word, 0) + 1
    return [word for word, _ in sorted(counts.items(), key=lambda item: (-item[1], item[0]))[:VOCAB_SIZE]]


def _train_embeddings(docs: list[dict], stoi: dict[str, int], quiet: bool):
    raw = []
    for doc in docs:
        title_ids = [stoi[word] for word in tokens(doc.get("title") or "") if word in stoi]
        candidates = []
        for sentence in split_sentences(doc_body(doc))[:6]:
            ids = [stoi[word] for word in tokens(sentence) if word in stoi]
            if ids:
                candidates.append(ids)
        if title_ids and candidates:
            raw.append((title_ids, candidates))

    rng = random.Random(SEED)
    emb = [[rng.uniform(-0.05, 0.05) for _ in range(DIM)] for _ in stoi]
    order = list(range(len(raw)))
    loss = 0.0
    for epoch in range(EMBED_EPOCHS):
        rng.shuffle(order)
        loss, steps = 0.0, 0
        for position, doc_index in enumerate(order):
            query_ids, candidates = raw[doc_index]
            positive_ids = candidates[rng.randrange(len(candidates))]
            other_index = order[rng.randrange(len(order))]
            if other_index == doc_index and len(order) > 1:
                other_index = order[(position + 1) % len(order)]
            negative_ids = raw[other_index][1][rng.randrange(len(raw[other_index][1]))]
            qvec = _encode(query_ids, emb)
            pvec = _encode(positive_ids, emb)
            nvec = _encode(negative_ids, emb)
            pos_parts = _parts(qvec, pvec)
            neg_parts = _parts(qvec, nvec)
            if pos_parts is None or neg_parts is None:
                continue
            pos_na, pos_nb, cos_pos = pos_parts
            neg_na, neg_nb, cos_neg = neg_parts
            margin_loss = MARGIN + cos_neg - cos_pos
            if margin_loss <= 0:
                continue
            gq_pos, gp_pos = _cos_gradients(qvec, pvec, pos_na, pos_nb, cos_pos)
            gq_neg, gn_neg = _cos_gradients(qvec, nvec, neg_na, neg_nb, cos_neg)
            _update(emb, query_ids, [a - b for a, b in zip(gq_pos, gq_neg)], EMBED_LR)
            _update(emb, positive_ids, gp_pos, EMBED_LR)
            _update(emb, negative_ids, [-value for value in gn_neg], EMBED_LR)
            loss += margin_loss
            steps += 1
        if not quiet and (epoch % 2 == 0 or epoch == EMBED_EPOCHS - 1):
            print(f"prim: embeddings epoch {epoch + 1}/{EMBED_EPOCHS} "
                  f"loss {loss / max(steps, 1):.4f} ({steps} updates)", flush=True)
    return emb, len(raw), loss / max(steps, 1)


def _first_sentence(doc: dict) -> str | None:
    description = (doc.get("description") or "").strip()
    sentences = split_sentences(description)
    if sentences:
        return sentences[0]
    body_sentences = split_sentences(doc.get("text") or "")
    return body_sentences[0] if body_sentences else None


def _train_reranker(docs: list[dict], stoi: dict[str, int], emb: list[list[float]],
                    quiet: bool):
    def vec(text: str):
        ids = [stoi[word] for word in tokens(text) if word in stoi]
        return _encode(ids, emb) if ids else None

    import prism_engine

    index = prism_engine.load_index()
    samples = []  # (features, label)
    rng = random.Random(SEED + 2)
    for doc in docs:
        title = doc.get("title") or ""
        positive = _first_sentence(doc)
        if not positive or not title:
            continue
        # Use the real search position for the page so the rank feature is honest.
        try:
            found = prism_engine.search_index(title, 10, index)
            rank = next((i for i, item in enumerate(found) if item.get("url") == doc.get("url")), 10)
        except Exception:
            rank = 0
        sentences = split_sentences(doc_body(doc))[:10]
        if not sentences:
            continue
        terms = tokens(title) or [title.lower()]
        # Half of the queries drop one title word, so overlap is not always perfect.
        if len(terms) > 1 and rng.random() < 0.5:
            del terms[rng.randrange(len(terms))]
        query = " ".join(terms)
        q_vec = vec(query)
        sentence_vecs = [vec(sentence) for sentence in sentences]
        for position, sentence in enumerate(sentences):
            features = sentence_features(query, sentence, doc, rank, position,
                                         q_vec, sentence_vecs[position])
            samples.append((features, 1.0 if sentence == positive else 0.0))
        # Creator questions: teach the model which sentence answers "who ...".
        creator = next((i for i, s in enumerate(sentences)
                        if CREATOR_RE.search(s.lower()) or PERSON_RE.match(s)), None)
        if creator is not None:
            who_query = "who created " + (" ".join(tokens(title)) or query)
            who_vec = vec(who_query)
            for position, sentence in enumerate(sentences):
                features = sentence_features(who_query, sentence, doc, rank, position,
                                             who_vec, sentence_vecs[position])
                samples.append((features, 1.0 if position == creator else 0.0))

    rng = random.Random(SEED + 1)
    weights = [0.0] * FEATURE_COUNT
    order = list(range(len(samples)))
    final_loss = 0.0
    for epoch in range(RERANK_EPOCHS):
        rng.shuffle(order)
        total = 0.0
        for index in order:
            features, label = samples[index]
            predicted = _sigmoid(_dot(weights, features))
            error = label - predicted
            for j in range(FEATURE_COUNT):
                weights[j] += RERANK_LR * error * features[j]
            total += -(label * math.log(max(predicted, 1e-9)) +
                       (1 - label) * math.log(max(1 - predicted, 1e-9)))
        final_loss = total / max(len(samples), 1)
        if not quiet and (epoch % 10 == 0 or epoch == RERANK_EPOCHS - 1):
            rounded = " ".join(f"{name}={weight:+.2f}" for name, weight in zip(FEATURE_NAMES, weights))
            print(f"prim: scorer epoch {epoch + 1}/{RERANK_EPOCHS} loss {final_loss:.4f} {rounded}",
                  flush=True)
    return weights, len(samples), final_loss


def train(index_path: Path = INDEX_PATH, quiet: bool = False):
    """Train word embeddings and the sentence scorer; write prim-model.json."""
    started = time.time()
    with open(index_path, encoding="utf-8") as handle:
        index = json.load(handle)
    docs = index.get("docs") or []
    if not docs:
        raise ValueError("The index has no documents to train on.")
    vocab = _build_vocab(docs)
    stoi = {word: i for i, word in enumerate(vocab)}
    emb, embed_docs, embed_loss = _train_embeddings(docs, stoi, quiet)
    weights, sample_count, ranker_loss = _train_reranker(docs, stoi, emb, quiet)
    for j, floor in WEIGHT_FLOORS.items():
        weights[j] = max(weights[j], floor)
    for j, ceiling in WEIGHT_CEILINGS.items():
        weights[j] = min(weights[j], ceiling)
    if not quiet:
        print("prim: final weights " +
              " ".join(f"{name}={weight:+.2f}" for name, weight in zip(FEATURE_NAMES, weights)), flush=True)
    model = {
        "name": "prim",
        "version": MODEL_VERSION,
        "dim": DIM,
        "vocab": vocab,
        "stop": sorted(STOP_WORDS),
        "features": FEATURE_NAMES,
        "weights": [round(weight, 5) for weight in weights],
        "docs": embed_docs,
        "samples": sample_count,
        "loss": round(embed_loss, 4),
        "scorer_loss": round(ranker_loss, 4),
        "quant": _quantize(emb),
    }
    MODEL_PATH.write_text(json.dumps(model, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    if not quiet:
        print(f"prim: saved {MODEL_PATH.name} ({MODEL_PATH.stat().st_size} bytes, "
              f"vocab {len(vocab)}, dim {DIM}, {sample_count} training sentences, "
              f"{time.time() - started:.1f}s)", flush=True)
    return model


def save() -> None:
    """Compatibility helper: retrain and save the model."""
    train()


# ----------------------------------------------------------------- inference

_model_lock = threading.Lock()
_model: dict | None = None


def load_model(path: Path = MODEL_PATH) -> dict:
    """Load prim-model.json into memory (cached)."""
    global _model
    if _model is not None:
        return _model
    with _model_lock:
        if _model is not None:
            return _model
        data = json.loads(path.read_text(encoding="utf-8"))
        vocab = data["vocab"]
        dim = int(data["dim"])
        emb = _dequantize(data["quant"], len(vocab), dim)
        _model = {
            "vocab": vocab,
            "stoi": {word: i for i, word in enumerate(vocab)},
            "dim": dim,
            "emb": emb,
            "weights": [float(weight) for weight in data["weights"]],
        }
        return _model


def ensure_model() -> dict:
    if not MODEL_PATH.exists():
        train()
    return load_model()


def encode_text(text: str, model: dict | None = None) -> list[float] | None:
    """Average word embeddings for the known tokens in text."""
    model = model or ensure_model()
    stoi = model["stoi"]
    ids = [stoi[word] for word in tokens(text) if word in stoi]
    if not ids:
        return None
    return _encode(ids, model["emb"])


def _answer(text: str, citations: list[dict] | None = None) -> dict:
    return {"text": text, "citations": citations or [], "kind": "ai", "label": "prim", "note": NOTE}


def ask(question: str, limit: int = 8) -> dict:
    """Answer a question from the Prism Index with the trained model."""
    question = (question or "").strip()
    if not question:
        return _answer("Ask me a question about a topic in the Prism Index.")
    chat_key = question.lower().strip(" ?!.")
    if chat_key in CHAT_REPLIES:
        return _answer(CHAT_REPLIES[chat_key])

    import prism_engine

    result = prism_engine.search(question, limit)
    docs = result.get("results") or []
    if not docs:
        return _answer("I could not find anything about that in the Prism Index.")

    model = ensure_model()
    weights = model["weights"]
    q_vec = encode_text(question, model)

    best = None  # (probability, sentence, doc)
    for rank, doc in enumerate(docs[:6]):
        for position, sentence in enumerate(split_sentences(doc_body(doc))[:14]):
            features = sentence_features(question, sentence, doc, rank, position,
                                         q_vec, encode_text(sentence, model))
            score = _dot(weights, features) + 0.2 / (1.0 + rank)
            if best is None or score > best[0]:
                best = (score, sentence, doc)

    fallback = result.get("answer")
    if best is None or (best[0] < 0.5 and fallback and fallback.get("text")):
        if fallback and fallback.get("text"):
            return _answer(fallback["text"], fallback.get("citations"))
        if best is None:
            return _answer("I am not sure how to answer that. Try rephrasing the question.")

    _, sentence, doc = best
    citation = {"title": doc.get("title") or doc.get("url"), "url": doc.get("url"), "domain": doc.get("domain")}
    return _answer(sentence, [citation])


def answer(question: str) -> str:
    """Backward-compatible helper: return only the answer text."""
    return ask(question)["text"]


if __name__ == "__main__":
    if "--train" in sys.argv:
        train()
    else:
        model = ensure_model()
        print(f"prim model ready: vocab {len(model['vocab'])}, dim {model['dim']}")
        for question in sys.argv[1:]:
            response = ask(question)
            print(f"Q: {question}")
            print(f"A: {response['text']}")
