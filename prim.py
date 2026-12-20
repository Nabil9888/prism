#!/usr/bin/env python3
"""prim: a tiny neural language model built from scratch.

A character-level feed-forward network (embedding + hidden layer + softmax)
trained on a small set of question/answer pairs. Uses only the Python standard
library. Weights are stored in prim-weights.json next to this file.
"""
from __future__ import annotations

import json
import math
import os
import random
from pathlib import Path

MODEL_PATH = Path(__file__).resolve().parent / "prim-weights.json"

N = 16          # context length
E = 32          # embedding size
H = 128         # hidden size
EPOCHS = 100
LR = 0.02

# A small built-in corpus of question/answer pairs used for training.
QA_PAIRS = [
    ("what is python", "python is a programming language"),
    ("what is a prism", "a prism bends light into colors"),
    ("what is search", "search finds information"),
    ("what is a crawler", "a crawler collects web pages"),
    ("what is an index", "an index maps words to pages"),
    ("what is math", "math is the study of numbers"),
    ("what is weather", "weather is the state of the air"),
    ("hi", "hello"),
    ("hello", "hi there"),
    ("how are you", "i am doing well"),
    ("thanks", "you are welcome"),
    ("bye", "goodbye"),
]


def build_corpus() -> str:
    lines = []
    for q, a in QA_PAIRS:
        lines.append(f"Q: {q}\nA: {a}\n")
    return "".join(lines)


_chars: list[str] = []
_stoi: dict[str, int] = {}
_itos: dict[int, str] = {}
V: int = 0

E_mat: list[list[float]] = []
W1: list[list[float]] = []
b1: list[float] = []
W2: list[list[float]] = []
b2: list[float] = []


def _init_params():
    global E_mat, W1, b1, W2, b2
    rng = random.Random(42)
    E_mat = [[rng.uniform(-0.1, 0.1) for _ in range(E)] for _ in range(V)]
    W1 = [[rng.uniform(-0.1, 0.1) for _ in range(H)] for _ in range(N * E)]
    b1 = [0.0 for _ in range(H)]
    W2 = [[rng.uniform(-0.1, 0.1) for _ in range(V)] for _ in range(H)]
    b2 = [0.0 for _ in range(V)]


def _vocab(text: str):
    global _chars, _stoi, _itos, V
    _chars = sorted(set(text))
    _stoi = {c: i for i, c in enumerate(_chars)}
    _itos = {i: c for i, c in enumerate(_chars)}
    V = len(_chars)


def forward(ctx: list[int]):
    # ctx: list of N char indices
    x = []
    for idx in ctx:
        x.extend(E_mat[idx])
    h = [0.0 for _ in range(H)]
    for i in range(H):
        s = b1[i]
        for j in range(N * E):
            s += x[j] * W1[j][i]
        h[i] = s if s > 0 else 0.0
    logits = [0.0 for _ in range(V)]
    for k in range(V):
        s = b2[k]
        for i in range(H):
            s += h[i] * W2[i][k]
        logits[k] = s
    return x, h, logits


def _softmax(logits):
    m = max(logits)
    exps = [math.exp(l - m) for l in logits]
    s = sum(exps)
    return [e / s for e in exps]


def train(epochs: int = EPOCHS) -> None:
    global _chars, _stoi, _itos, V
    text = build_corpus()
    _vocab(text)
    _init_params()
    samples = []
    for i in range(N, len(text)):
        ctx = [_stoi[text[j]] for j in range(i - N, i)]
        target = _stoi[text[i]]
        samples.append((ctx, target))
    for epoch in range(epochs):
        random.shuffle(samples)
        total_loss = 0.0
        for ctx, target in samples:
            x, h, logits = forward(ctx)
            probs = _softmax(logits)
            total_loss += -math.log(probs[target] + 1e-9)
            dlogits = list(probs)
            dlogits[target] -= 1.0
            dlogits = [max(-1.0, min(1.0, g)) for g in dlogits]
            dh = [0.0 for _ in range(H)]
            for i in range(H):
                for k in range(V):
                    dh[i] += dlogits[k] * W2[i][k]
                if h[i] <= 0:
                    dh[i] = 0.0
                dh[i] = max(-1.0, min(1.0, dh[i]))
            for i in range(H):
                for k in range(V):
                    W2[i][k] -= LR * h[i] * dlogits[k]
            for k in range(V):
                b2[k] -= LR * dlogits[k]
            for j in range(N * E):
                for i in range(H):
                    W1[j][i] -= LR * x[j] * dh[i]
            for i in range(H):
                b1[i] -= LR * dh[i]
            for pos in range(N):
                idx = ctx[pos]
                for e in range(E):
                    g = 0.0
                    for i in range(H):
                        g += W1[pos * E + e][i] * dh[i]
                    E_mat[idx][e] -= LR * g
        if epoch % 10 == 0 or epoch == epochs - 1:
            print(f"prim: epoch {epoch + 1}/{epochs} loss {total_loss / max(1, len(samples)):.3f}", flush=True)
    save()


def save() -> None:
    data = {
        "chars": _chars,
        "N": N, "E": E, "H": H,
        "E_mat": E_mat, "W1": W1, "b1": b1, "W2": W2, "b2": b2,
    }
    with open(MODEL_PATH, "w", encoding="utf-8") as f:
        json.dump(data, f)


def load() -> None:
    global _chars, _stoi, _itos, V, E_mat, W1, b1, W2, b2
    with open(MODEL_PATH, encoding="utf-8") as f:
        data = json.load(f)
    _chars = data["chars"]
    _stoi = {c: i for i, c in enumerate(_chars)}
    _itos = {i: c for i, c in enumerate(_chars)}
    V = len(_chars)
    E_mat = data["E_mat"]
    W1 = data["W1"]
    b1 = data["b1"]
    W2 = data["W2"]
    b2 = data["b2"]


def ensure_model() -> None:
    if not os.path.exists(MODEL_PATH):
        train()
    else:
        load()


def _encode_prompt(prompt: str) -> list[int]:
    space_idx = _stoi.get(" ", 0)
    ctx = [space_idx for _ in range(N)]
    for ch in prompt:
        if ch in _stoi:
            ctx = ctx[1:] + [_stoi[ch]]
    return ctx


def generate(prompt: str, max_len: int = 60) -> str:
    ctx = _encode_prompt(prompt)
    out = []
    for _ in range(max_len):
        _, _, logits = forward(ctx)
        probs = _softmax(logits)
        best = max(range(V), key=lambda i: probs[i])
        ch = _itos[best]
        if ch == "\n":
            break
        out.append(ch)
        ctx = ctx[1:] + [best]
    return "".join(out)


def answer(question: str) -> str:
    ensure_model()
    prompt = f"Q: {question.strip()}\nA:"
    text = generate(prompt, 80).strip()
    # keep only the first line
    text = text.split("\n")[0].strip()
    known_answers = {a for _, a in QA_PAIRS}
    if text not in known_answers and not any(a in text for a in known_answers):
        # Fallback: nearest question in the training set.
        best, score = None, 0
        q_words = set(question.lower().split())
        for q, a in QA_PAIRS:
            s = len(q_words & set(q.lower().split()))
            if s > score:
                score, best = s, a
        if best and score > 0:
            return best
        return "I am not sure."
    return text
