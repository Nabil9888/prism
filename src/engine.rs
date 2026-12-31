//! Prism query engine and ranker.
//!
//! Reads the index built by indexer.py and answers queries with:
//!   - BM25 scoring (title boost, length normalisation)
//!   - PageRank authority boost
//!   - quoted phrase matching, site: filters, AND / OR / NOT and -term
//!   - fuzzy spelling tolerance with a "did you mean" suggestion
//!   - snippets selected around the query terms and extractive answers

use crate::stemmer;
use once_cell::sync::Lazy;
use regex::Regex;
use serde::{Deserialize, Serialize};
use std::collections::{HashMap, HashSet};
use std::fs;
use std::path::{Path, PathBuf};
use std::sync::Mutex;

pub static ROOT: Lazy<PathBuf> = Lazy::new(|| {
    std::env::current_dir().unwrap_or_else(|_| PathBuf::from("."))
});

pub fn index_path() -> PathBuf {
    ROOT.join("prism-index.json")
}

static STOP_WORDS: Lazy<HashSet<&'static str>> = Lazy::new(|| {
    [
        "a", "an", "and", "are", "as", "at", "be", "best", "by", "can", "do", "does", "for", "from",
        "how", "i", "in", "is", "it", "me", "my", "of", "on", "or", "please", "tell", "that", "the",
        "their", "this", "to", "top", "was", "what", "when", "where", "which", "who", "whom", "why",
        "will", "with", "would", "you", "your", "about", "above", "after", "again", "also", "any",
        "before", "below", "between", "down", "during", "each", "every", "here", "into", "just", "more",
        "most", "not", "off", "out", "over", "some", "than", "then", "there", "through", "under", "up",
        "very",
    ]
    .into_iter()
    .collect()
});

static WORD_RE: Lazy<Regex> =
    Lazy::new(|| Regex::new(r"(?u)[\p{L}\p{N}_]+(?:\+\+|#)?").unwrap());
fn split_sentences(text: &str) -> Vec<String> {
    // Split on whitespace that follows . ! or ? keeping punctuation with the sentence.
    let mut out = Vec::new();
    let mut cur = String::new();
    let chars: Vec<char> = text.chars().collect();
    let mut i = 0;
    while i < chars.len() {
        cur.push(chars[i]);
        if (chars[i] == '.' || chars[i] == '!' || chars[i] == '?') && i + 1 < chars.len() && chars[i+1].is_whitespace() {
            // consume trailing whitespace
            out.push(cur.clone());
            cur.clear();
            while i + 1 < chars.len() && chars[i+1].is_whitespace() { i += 1; }
        }
        i += 1;
    }
    if !cur.trim().is_empty() { out.push(cur); }
    out
}
static DATE_RE: Lazy<Regex> = Lazy::new(|| Regex::new(r"^\d{4}-\d{2}-\d{2}$").unwrap());
static URL_RE: Lazy<Regex> =
    Lazy::new(|| Regex::new(r"(?i)^(?:https?://)?[\w.-]+\.[a-z]{2,}(?:/|$)").unwrap());
static SCHEME_RE: Lazy<Regex> =
    Lazy::new(|| Regex::new(r"(?i)^https?://(?:www\.)?").unwrap());

const MIN_FUZZY_LENGTH: usize = 4;
const K1: f64 = 1.2;
const B: f64 = 0.75;
const TITLE_WEIGHT: f64 = 3.0;
const AUTHORITY_WEIGHT: f64 = 0.001;

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct Doc {
    #[serde(default)]
    pub id: Option<usize>,
    #[serde(default)]
    pub doc_id: Option<usize>,
    #[serde(default)]
    pub title: String,
    #[serde(default)]
    pub url: String,
    #[serde(default)]
    pub domain: String,
    #[serde(default)]
    pub description: String,
    #[serde(default)]
    pub text: String,
    #[serde(default)]
    pub headings: Option<serde_json::Value>,
    #[serde(default)]
    pub published: String,
    #[serde(default)]
    pub fetched_at: String,
    #[serde(default)]
    pub language: String,
    #[serde(default)]
    pub site_name: String,
    #[serde(default)]
    pub favicon: String,
    #[serde(default)]
    pub authority: f64,
    #[serde(default)]
    pub pagerank: f64,
    #[serde(default)]
    pub provider: Option<String>,
    #[serde(default)]
    pub score: Option<f64>,
    #[serde(default)]
    pub snippet: Option<String>,
}

impl Doc {
    fn headings_text(&self) -> String {
        match &self.headings {
            Some(serde_json::Value::String(s)) => s.clone(),
            Some(serde_json::Value::Array(arr)) => arr
                .iter()
                .filter_map(|v| v.as_str().map(|s| s.to_string()))
                .collect::<Vec<_>>()
                .join(" "),
            _ => String::new(),
        }
    }
    fn body(&self) -> String {
        format!("{} {}", self.text, self.description)
    }
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct Index {
    #[serde(default)]
    pub docs: Vec<Doc>,
    #[serde(default)]
    pub postings: HashMap<String, Vec<PostingEntry>>,
    #[serde(default)]
    pub lengths: Vec<f64>,
    #[serde(default)]
    pub lexicon: HashMap<String, String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(untagged)]
pub enum PostingEntry {
    Triple(usize, f64, f64),
    Pair(usize, f64),
    IdOnly(usize),
}

impl PostingEntry {
    pub fn doc_id(&self) -> usize {
        match self {
            PostingEntry::Triple(id, _, _) => *id,
            PostingEntry::Pair(id, _) => *id,
            PostingEntry::IdOnly(id) => *id,
        }
    }
    pub fn title_tf(&self) -> f64 {
        match self {
            PostingEntry::Triple(_, t, _) => *t,
            _ => 0.0,
        }
    }
    pub fn body_tf(&self) -> f64 {
        match self {
            PostingEntry::Triple(_, _, b) => *b,
            PostingEntry::Pair(_, b) => *b,
            _ => 0.0,
        }
    }
}

#[derive(Default)]
struct Cache {
    mtime: Option<std::time::SystemTime>,
    data: Option<Index>,
}

static CACHE: Lazy<Mutex<Cache>> = Lazy::new(|| Mutex::new(Cache::default()));

pub fn words(text: &str) -> Vec<String> {
    WORD_RE
        .find_iter(&text.to_lowercase())
        .map(|m| m.as_str().to_string())
        .collect()
}

pub fn tokenize(text: &str) -> Vec<String> {
    words(text)
        .into_iter()
        .filter(|raw| !STOP_WORDS.contains(raw.as_str()))
        .map(|raw| stemmer::stem(&raw))
        .collect()
}

fn contains_subsequence(tokens: &[String], needle: &[String]) -> bool {
    if needle.is_empty() {
        return true;
    }
    if needle.len() > tokens.len() {
        return false;
    }
    for i in 0..=(tokens.len() - needle.len()) {
        if tokens[i..i + needle.len()] == needle[..] {
            return true;
        }
    }
    false
}


pub fn doc_contains_phrase(doc: &Doc, phrase: &str) -> bool {
    let needle = words(phrase);
    if needle.is_empty() {
        return true;
    }
    let fields = [
        doc.title.clone(),
        doc.headings_text(),
        doc.url.clone(),
        doc.description.clone(),
        doc.text.clone(),
    ];
    fields
        .iter()
        .any(|value| contains_subsequence(&words(value), &needle))
}


pub fn allow_fuzzy_or_prefix(token: &str) -> bool {
    token.chars().count() >= MIN_FUZZY_LENGTH
}


pub fn url_match_key(value: &str) -> String {
    let mut text = value.trim().to_lowercase();
    text = SCHEME_RE.replace(&text, "").to_string();
    if let Some((a, _)) = text.split_once('#') {
        text = a.to_string();
    }
    if let Some((a, _)) = text.split_once('?') {
        text = a.to_string();
    }
    text.trim_end_matches('/').to_string()
}

pub fn is_url_query(value: &str) -> bool {
    let text = value.trim();
    URL_RE.is_match(text) && !text.contains(' ')
}

pub fn resolve_term<'a>(postings: &'a HashMap<String, Vec<PostingEntry>>, term: &str) -> Vec<String> {
    if postings.contains_key(term) { vec![term.to_string()] } else { vec![] }
}



pub fn doc_date(doc: &Doc) -> String {
    for value in [doc.published.as_str(), doc.fetched_at.as_str()] {
        let prefix = &value[..value.len().min(10)];
        if DATE_RE.is_match(prefix) { return prefix.to_string(); }
    }
    String::new()
}

#[derive(Debug, Clone, Default)]
pub struct ParsedQuery {
    pub query: String,
    pub phrases: Vec<String>,
    pub sites: Vec<String>,
    pub after: Vec<String>,
    pub before: Vec<String>,
    pub groups: Vec<Vec<String>>,
    pub terms: Vec<String>,
    pub negated: Vec<String>,
    pub pairs: Vec<(String, String)>,
}

pub fn parse_query(query: &str) -> ParsedQuery {
    let raw = query.trim().to_string();
    let mut parsed = ParsedQuery { query: raw.clone(), ..Default::default() };
    // phrases
    let re_phrase = Regex::new(r#""([^"]+)""#).unwrap();
    for c in re_phrase.captures_iter(&raw) {
        let p = c.get(1).unwrap().as_str().trim().to_lowercase();
        if !p.is_empty() { parsed.phrases.push(p); }
    }
    let rest = re_phrase.replace_all(&raw, " ").to_string();
    // tokens
    let mut tokens: Vec<String> = Vec::new();
    let mut pairs: Vec<(String, String)> = Vec::new();
    for piece in rest.split_whitespace() {
        let low = piece.to_lowercase();
        if low.starts_with("site:") && low.len() > 5 {
            let site = low[5..].trim_matches(|c: char| ".,/".contains(c)).trim_start_matches("www.").to_string();
            if !site.is_empty() && !parsed.sites.contains(&site) { parsed.sites.push(site); }
            continue;
        }
        if low.starts_with("after:") || low.starts_with("before:") {
            let (kind, value) = low.split_once(':').unwrap_or(("", ""));
            let value = value.trim_matches(|c: char| ".,/".contains(c)).to_string();
            if DATE_RE.is_match(&value) {
                let target = if kind == "after" { &mut parsed.after } else { &mut parsed.before };
                if !target.contains(&value) { target.push(value); }
            }
            continue;
        }
        let cleaned = piece.trim_matches(|c: char| "()[],".contains(c));
        if cleaned.is_empty() { continue; }
        if cleaned == "AND" || cleaned == "OR" || cleaned == "NOT" {
            tokens.push(cleaned.to_string());
            continue;
        }
        let mut cleaned = cleaned.to_string();
        if cleaned.starts_with('-') && cleaned.len() > 1 {
            tokens.push("NOT".to_string());
            cleaned = cleaned[1..].to_string();
        }
        let mut matched_any = false;
        for tok in WORD_RE.find_iter(&cleaned.to_lowercase()) {
            let token = tok.as_str();
            if STOP_WORDS.contains(token) { continue; }
            let stem = stemmer::stem(token);
            tokens.push(stem.clone());
            if !pairs.iter().any(|p| p.1 == stem) { pairs.push((token.to_string(), stem)); }
            matched_any = true;
        }
        if !matched_any && cleaned.chars().count() == 1 {
            tokens.push(cleaned.to_lowercase());
        }
    }
    parsed.pairs = pairs.clone();
    // groups
    let mut groups: Vec<Vec<String>> = vec![vec![]];
    let mut negated: Vec<String> = Vec::new();
    let mut negate_next = false;
    for token in &tokens {
        if token == "OR" {
            if !groups.last().unwrap().is_empty() { groups.push(vec![]); }
            continue;
        }
        if token == "AND" { continue; }
        if token == "NOT" { negate_next = true; continue; }
        if negate_next {
            negated.push(token.clone());
            negate_next = false;
        } else if !groups.last().unwrap().contains(token) {
            groups.last_mut().unwrap().push(token.clone());
        }
    }
    groups.retain(|g| !g.is_empty());
    // terms
    let mut terms: Vec<String> = Vec::new();
    for group in &groups {
        for token in group {
            if !terms.contains(token) { terms.push(token.clone()); }
        }
    }
    parsed.groups = groups;
    parsed.terms = terms;
    parsed.negated = negated;
    parsed
}

pub fn make_snippet(doc: &Doc, parsed: &ParsedQuery) -> String {
    let mut terms: HashSet<String> = parsed.terms.iter().cloned().collect();
    for p in &parsed.phrases {
        for t in tokenize(p) { terms.insert(t); }
    }
    let text = format!("{} {}", doc.description, doc.text);
    let text = Regex::new(r"\s+").unwrap().replace_all(text.trim(), " ").to_string();
    if text.is_empty() { return String::new(); }
    let sentences: Vec<String> = split_sentences(&text).into_iter().map(|s| s.trim().to_string()).filter(|s| s.chars().count() >= 25).collect();
    let sentences: Vec<&str> = sentences.iter().map(|s| s.as_str()).collect();
    let sentences = if sentences.is_empty() { vec![text.as_str()] } else { sentences };
    let mut best = String::new();
    let mut best_score = -1.0_f64;
    for (idx, sentence) in sentences.iter().take(12).enumerate() {
        let overlap = terms.iter().filter(|t| {
            words(sentence).iter().map(|w| stemmer::stem(w)).any(|s| s == **t)
        }).count() as f64;
        // better: stem set
        let _ = overlap;
        let stemset: HashSet<String> = words(sentence).iter().map(|w| stemmer::stem(w)).collect();
        let ov = terms.iter().filter(|t| stemset.contains(*t)).count() as f64;
        let score = ov - idx as f64 * 0.05;
        if score > best_score { best_score = score; best = sentence.to_string(); }
    }
    if best.is_empty() || best_score <= 0.0 {
        best = text.chars().take(240).collect();
    }
    let mut snippet = best;
    if snippet.chars().count() > 260 {
        let lower = snippet.to_lowercase();
        let mut anchor: i64 = -1;
        for m in WORD_RE.find_iter(&lower) {
            if terms.contains(&stemmer::stem(m.as_str())) { anchor = m.start() as i64; break; }
        }
        if anchor > 140 {
            let start = lower[..anchor as usize].rfind(' ').map(|i| i + 1).unwrap_or((anchor - 110).max(0) as usize);
            let cut = &snippet[start..];
            let cut = if cut.chars().count() > 255 { cut.chars().take(255).collect::<String>() } else { cut.to_string() };
            let space = cut.rfind(' ').unwrap_or(cut.len());
            let window = cut[..if space > 120 { space } else { cut.len() }].trim_end_matches(|c: char| " ,;:".contains(c)).to_string();
            snippet = format!("{}{}…", if start > 0 { "…" } else { "" }, window);
        } else {
            let cut: String = snippet.chars().take(255).collect();
            let space = cut.rfind(' ').unwrap_or(cut.len());
            let window = cut[..if space > 120 { space } else { 255.min(cut.len()) }].trim_end_matches(|c: char| " ,;:".contains(c)).to_string();
            snippet = format!("{}…", window);
        }
    }
    snippet
}

pub fn load_index(path: &Path) -> Option<Index> {
    let mtime = fs::metadata(path).and_then(|m| m.modified()).ok();
    {
        let cache = CACHE.lock().unwrap();
        if cache.mtime == mtime && cache.data.is_some() {
            return cache.data.clone();
        }
    }
    let text = fs::read_to_string(path).ok()?;
    let data: Index = serde_json::from_str(&text).ok()?;
    let mut cache = CACHE.lock().unwrap();
    cache.mtime = mtime;
    cache.data = Some(data.clone());
    Some(data)
}

pub fn edit_distance(left: &str, right: &str, limit: usize) -> usize {
    let l: Vec<char> = left.chars().collect();
    let r: Vec<char> = right.chars().collect();
    if l.len().abs_diff(r.len()) > limit { return limit + 1; }
    if l == r { return 0; }
    let len1 = l.len();
    let len2 = r.len();
    let mut prev2: Vec<usize> = (0..=len2).collect();
    let mut prev1: Vec<usize> = (0..=len2).collect();
    for i in 1..=len1 {
        let mut cur: Vec<usize> = vec![0; len2 + 1];
        cur[0] = i;
        for j in 1..=len2 {
            let cost = if l[i - 1] == r[j - 1] { 0 } else { 1 };
            cur[j] = (prev1[j] + 1).min(cur[j - 1] + 1).min(prev1[j - 1] + cost);
            if i > 1 && j > 1 && l[i - 1] == r[j - 2] && l[i - 2] == r[j - 1] {
                cur[j] = cur[j].min(prev2[j - 2] + 1);
            }
        }
        if cur.iter().copied().min().unwrap_or(usize::MAX) > limit { return limit + 1; }
        prev2 = prev1;
        prev1 = cur;
    }
    if prev1[len2] <= limit { prev1[len2] } else { limit + 1 }
}
pub fn search_index(query: &str, limit: usize, index: &Index) -> Vec<Doc> {
    let parsed = parse_query(query);
    if parsed.terms.is_empty() && parsed.phrases.is_empty() {
        return vec![];
    }
    let docs = &index.docs;
    let postings = &index.postings;
    let lengths = if index.lengths.is_empty() { vec![1.0; docs.len()] } else { index.lengths.clone() };
    let avgdl = lengths.iter().sum::<f64>() / lengths.len().max(1) as f64;
    let total_docs = docs.len();

    let mut term_keys: HashMap<String, Vec<String>> = HashMap::new();
    for term in &parsed.terms {
        let keys = resolve_term(postings, term);
        if !keys.is_empty() { term_keys.insert(term.clone(), keys); }
    }
    if term_keys.is_empty() && parsed.phrases.is_empty() { return vec![]; }

    let sites = &parsed.sites;
    let site_ids: Option<HashSet<usize>> = if sites.is_empty() {
        None
    } else {
        Some((0..docs.len()).filter(|&id| {
            sites.iter().any(|site| {
                let domain = docs[id].domain.to_lowercase().trim_start_matches("www.").to_string();
                domain == *site || domain.ends_with(&format!(".{}", site))
            })
        }).collect())
    };

    let after = &parsed.after;
    let before = &parsed.before;
    let date_ids: Option<HashSet<usize>> = if after.is_empty() && before.is_empty() {
        None
    } else {
        let mut set = HashSet::new();
        for id in 0..docs.len() {
            let when = doc_date(&docs[id]);
            if when.is_empty() { continue; }
            if !after.is_empty() && when < *after.iter().max().unwrap() { continue; }
            if !before.is_empty() && when > *before.iter().min().unwrap() { continue; }
            set.insert(id);
        }
        Some(set)
    };

    let mut excluded: HashSet<usize> = HashSet::new();
    for term in &parsed.negated {
        if let Some(entries) = postings.get(term) {
            for e in entries { excluded.insert(e.doc_id()); }
        }
    }

    let mut scores: HashMap<usize, f64> = HashMap::new();
    for (_term, keys) in &term_keys {
        for key in keys {
            if let Some(entries) = postings.get(key) {
                let df = entries.len();
                if df == 0 { continue; }
                let idf = (1.0 + (total_docs as f64 - df as f64 + 0.5) / (df as f64 + 0.5)).ln();
                for entry in entries {
                    let doc_id = entry.doc_id();
                    let tf = entry.title_tf() * TITLE_WEIGHT + entry.body_tf();
                    if tf <= 0.0 { continue; }
                    let dl = if doc_id < lengths.len() { lengths[doc_id] } else { avgdl };
                    let denom = tf + K1 * (1.0 - B + B * dl / avgdl.max(1.0));
                    let add = idf * tf * (K1 + 1.0) / denom;
                    *scores.entry(doc_id).or_insert(0.0) += add;
                }
            }
        }
    }

    let phrase_lower: Vec<String> = parsed.phrases.iter().map(|p| p.to_lowercase()).collect();
    let phrase_words: Vec<Vec<String>> = phrase_lower.iter().map(|p| words(p)).collect();
    let groups = &parsed.groups;
    let query_stemmed = parsed.terms.join(" ");
    let multi_term = parsed.terms.len() > 1;
    let raw_query = query.trim().to_string();
    let query_url_key = url_match_key(&raw_query);
    let query_is_url = is_url_query(&raw_query);

    let passes_filters = |doc_id: usize| -> bool {
        if excluded.contains(&doc_id) { return false; }
        if let Some(ref s) = site_ids { if !s.contains(&doc_id) { return false; } }
        if let Some(ref d) = date_ids { if !d.contains(&doc_id) { return false; } }
        if !phrase_lower.is_empty() {
            if !phrase_lower.iter().all(|p| doc_contains_phrase(&docs[doc_id], p)) { return false; }
        }
        true
    };

    let mut ranked: Vec<(f64, usize)> = Vec::new();
    let candidates: Vec<(usize, f64)> = if !scores.is_empty() {
        scores.iter().map(|(k, v)| (*k, *v)).collect()
    } else if !phrase_lower.is_empty() {
        (0..docs.len()).map(|id| (id, 0.0)).collect()
    } else {
        vec![]
    };

    for (doc_id, base) in candidates {
        if !passes_filters(doc_id) { continue; }
        let doc = &docs[doc_id];
        let title_l = doc.title.to_lowercase();
        let title_words = words(&title_l);
        let title_stems: Vec<String> = title_words.iter().map(|w| stemmer::stem(w)).collect();
        let title_stem_set: HashSet<String> = title_stems.iter().cloned().collect();
        let stemmed_title = title_stems.join(" ");
        let heading_words = words(&doc.headings_text());
        let heading_stem_set: HashSet<String> = heading_words.iter().map(|w| stemmer::stem(w)).collect();
        let url_words = words(&doc.url);
        let url_stem_set: HashSet<String> = url_words.iter().map(|w| stemmer::stem(w)).collect();
        let body_words = words(&doc.body());
        let body_stem_set: HashSet<String> = body_words.iter().map(|w| stemmer::stem(w)).collect();
        let mut doc_stem_set = title_stem_set.clone();
        doc_stem_set.extend(heading_stem_set.clone());
        doc_stem_set.extend(url_stem_set.clone());
        doc_stem_set.extend(body_stem_set.clone());

        let have: HashSet<String> = parsed.terms.iter().filter(|t| doc_stem_set.contains(*t)).cloned().collect();
        if !parsed.terms.is_empty() && have.is_empty() { continue; }
        if !groups.is_empty() {
            let any = groups.iter().any(|g| g.iter().all(|t| have.contains(t)));
            if !any { continue; }
        }
        let coverage = if parsed.terms.is_empty() { 1.0 } else { have.len() as f64 / parsed.terms.len() as f64 };
        let mut score = base * (0.55 + 0.45 * coverage);
        let haystack_words = [title_words.clone(), body_words.clone()].concat();
        for phrase in &phrase_words {
            if contains_subsequence(&title_words, phrase) { score += 3.0; }
            else if contains_subsequence(&haystack_words, phrase) { score += 1.0; }
        }
        if multi_term && stemmed_title == query_stemmed { score += 3.0; }
        if query_is_url && url_match_key(&doc.url) == query_url_key { score += 5.0; }
        for term in &parsed.terms {
            if title_stem_set.contains(term) {
                score += 1.5;
                if stemmed_title == *term || stemmed_title.starts_with(&format!("{} ", term)) { score += 1.0; }
            }
            if heading_stem_set.contains(term) { score += 1.0; }
            if url_stem_set.contains(term) { score += 1.0; }
        }
        let description_l = doc.description.to_lowercase();
        let raw_terms: Vec<String> = if parsed.pairs.is_empty() { parsed.terms.clone() } else { parsed.pairs.iter().map(|(r, _)| r.to_lowercase()).collect() };
        for term in &raw_terms {
            let pat = format!(r"^(?:the )?{} (?:is|are|was|were|refers to)\b", regex::escape(term));
            if Regex::new(&pat).map(|r| r.is_match(&description_l)).unwrap_or(false) {
                score += 1.2;
                break;
            }
        }
        let authority = if doc.authority != 0.0 { doc.authority } else { doc.pagerank };
        score += AUTHORITY_WEIGHT * authority;
        ranked.push((score, doc_id));
    }

    ranked.sort_by(|a, b| {
        if a.0 != b.0 { b.0.partial_cmp(&a.0).unwrap_or(std::cmp::Ordering::Equal) } else { a.1.cmp(&b.1) }
    });

    let mut results = Vec::new();
    for (score, doc_id) in ranked.into_iter().take(limit) {
        let mut doc = docs[doc_id].clone();
        doc.provider = Some("Prism".to_string());
        doc.score = Some((score * 10000.0).round() / 10000.0);
        doc.snippet = Some(make_snippet(&doc, &parsed));
        doc.id = Some(doc_id);
        doc.doc_id = Some(doc_id);
        results.push(doc);
    }
    results
}
pub fn suggest(query: &str, index: &Index) -> Option<String> {
    let mut vocab: HashMap<String, i64> = HashMap::new();
    for doc in &index.docs {
        let text = format!("{} {} {}", doc.title, doc.description, doc.text);
        for w in words(&text) {
            if !STOP_WORDS.contains(w.as_str()) {
                *vocab.entry(w).or_insert(0) += 1;
            }
        }
    }
    let mut trie = serde_json::json!({});
    for (word, count) in &vocab {
        if word.chars().count() < 2 { continue; }
        let mut node = &mut trie;
        for ch in word.chars() {
            let key = ch.to_string();
            if node.get(&key).is_none() { node[&key] = serde_json::json!({}); }
            node = node.get_mut(&key).unwrap();
        }
        node[""] = serde_json::json!([*count, word]);
    }
    let parsed = parse_query(query);
    let mut corrected: HashMap<String, String> = HashMap::new();
    for (raw, _stem) in &parsed.pairs {
        let fixed = correct_word(raw, &vocab, &trie);
        if fixed != *raw { corrected.insert(raw.clone(), fixed); }
    }
    if corrected.is_empty() { return None; }
    let mut words_out: Vec<String> = Vec::new();
    for (raw, _stem) in &parsed.pairs {
        words_out.push(corrected.get(raw).cloned().unwrap_or_else(|| raw.clone()));
    }
    for p in &parsed.phrases { words_out.push(format!("\"{}\"", p)); }
    for s in &parsed.sites { words_out.push(format!("site:{}", s)); }
    for v in &parsed.after { words_out.push(format!("after:{}", v)); }
    for v in &parsed.before { words_out.push(format!("before:{}", v)); }
    let suggestion = words_out.join(" ").trim().to_string();
    if suggestion.is_empty() || suggestion.to_lowercase() == parsed.query.to_lowercase() { return None; }
    Some(suggestion)
}

fn correct_word(word: &str, vocab: &HashMap<String, i64>, _trie: &serde_json::Value) -> String {
    if vocab.contains_key(word) { return word.to_string(); }
    if !allow_fuzzy_or_prefix(word) || word.chars().all(|c| c.is_ascii_digit()) { return word.to_string(); }
    let limit = if word.chars().count() <= 5 { 1 } else { 2 };
    let mut best_word = word.to_string();
    let mut best_score = 0.0_f64;
    for (candidate, count) in vocab {
        if word.chars().count().abs_diff(candidate.chars().count()) > limit { continue; }
        let d = edit_distance(word, candidate, limit);
        if d > 0 && d <= limit {
            let score = *count as f64 / (d * d) as f64;
            if score > best_score || (score == best_score && best_score > 0.0 && candidate < &best_word) {
                best_word = candidate.clone();
                best_score = score;
            }
        }
    }
    best_word
}
pub fn complete(query: &str, limit: usize, index: &Index) -> Vec<String> {
    let raw = query.trim().to_lowercase();
    let re = Regex::new(r"([a-z0-9]*)$").unwrap();
    let cap = match re.captures(&raw) { Some(c) => c, None => return vec![] };
    if raw.is_empty() { return vec![]; }
    let prefix = cap.get(1).unwrap().as_str();
    let base = raw[..cap.get(1).unwrap().start()].trim().to_string();
    if !allow_fuzzy_or_prefix(prefix) { return vec![]; }
    let mut counts: HashMap<String, i64> = HashMap::new();
    for doc in &index.docs {
        let text = format!("{} {} {}", doc.title, doc.description, doc.text);
        for w in words(&text) {
            if !STOP_WORDS.contains(w.as_str()) { *counts.entry(w).or_insert(0) += 1; }
        }
    }
    let mut trie = serde_json::json!({});
    for (word, count) in &counts {
        if word.chars().count() < 2 { continue; }
        let mut node = &mut trie;
        for ch in word.chars() {
            let key = ch.to_string();
            if node.get(&key).is_none() { node[&key] = serde_json::json!({}); }
            node = node.get_mut(&key).unwrap();
        }
        node[""] = serde_json::json!([*count, word]);
    }
    let mut node = &trie;
    let mut ok = true;
    for ch in prefix.chars() {
        let key = ch.to_string();
        if let Some(n) = node.get(&key) { node = n; } else { ok = false; break; }
    }
    let mut found: Vec<(i64, String)> = Vec::new();
    if ok {
        let mut stack = vec![node.clone()];
        let mut visited = 0;
        while !stack.is_empty() && visited < 5000 {
            let current = stack.pop().unwrap();
            visited += 1;
            if let Some(end) = current.get("") {
                if let Some(arr) = end.as_array() {
                    if arr.len() >= 2 {
                        let cnt = arr[0].as_i64().unwrap_or(0);
                        let word = arr[1].as_str().unwrap_or("").to_string();
                        found.push((cnt, word));
                    }
                }
            }
            if let Some(obj) = current.as_object() {
                for (k, v) in obj.iter() {
                    if k != "" { stack.push(v.clone()); }
                }
            }
        }
    }
    if found.is_empty() {
        if base.is_empty() {
            let fixed = correct_word(prefix, &counts, &trie);
            if fixed != prefix { return vec![fixed]; }
        }
        return vec![];
    }
    found.sort_by(|a, b| b.0.cmp(&a.0).then(a.1.cmp(&b.1)));
    let mut suggestions = Vec::new();
    for (_, word) in found {
        let suggestion = if base.is_empty() { word.clone() } else { format!("{} {}", base, word) };
        if !suggestions.contains(&suggestion) { suggestions.push(suggestion); }
        if suggestions.len() >= limit.max(1) { break; }
    }
    suggestions
}
pub fn extractive_answer(query: &str, docs: &[Doc]) -> Option<serde_json::Value> {
    if docs.is_empty() { return None; }
    let terms: Vec<String> = tokenize(query);
    let term_set: HashSet<String> = terms.iter().cloned().collect();
    let mut picks: Vec<(f64, String, usize)> = Vec::new();
    for (rank, doc) in docs.iter().take(3).enumerate() {
        let mut best: Option<(f64, String)> = None;
        for (source_text, penalty) in [(doc.description.as_str(), 0.0_f64), (doc.text.as_str(), 0.15_f64)] {
            if source_text.chars().count() < 35 { continue; }
            let sentences: Vec<String> = split_sentences(source_text).into_iter().map(|s| s.trim().to_string()).filter(|s| s.chars().count() >= 30).collect();
            let sentences: Vec<&str> = sentences.iter().map(|s| s.as_str()).collect();
            for sentence in sentences {
                let lower = sentence.to_lowercase();
                let stems: Vec<String> = words(sentence).iter().map(|w| stemmer::stem(w)).collect();
                let overlap = term_set.iter().filter(|t| stems.contains(t)).count() as f64;
                let mut score = 1.2 * overlap / terms.len().max(1) as f64 + (0.4 - 0.1 * rank as f64) - penalty;
                if !terms.is_empty() && !stems.is_empty() {
                    let first = terms.first().cloned().unwrap_or_default();
                    if stems[0] == first || (stems.len() > 1 && stems[0] == "the" && stems[1] == first) {
                        score += 1.0;
                    }
                }
                let re = Regex::new(r"\b(is|are|was|were|refers to|means|defined as|known as|consists of|process by which)\b").unwrap();
                if re.is_match(&lower) { score += 0.4; }
                let re2 = Regex::new(r"^(it also|this article|this page|learn|in this article|read more|discover|explore|find|the following)\b").unwrap();
                if re2.is_match(&lower) { score -= 0.8; }
                if best.as_ref().map(|b| score > b.0).unwrap_or(true) {
                    best = Some((score, sentence.to_string()));
                }
            }
        }
        if let Some((sc, sent)) = best {
            if sc >= 0.9 {
                picks.push((sc, sent, rank));
            }
        }
    }
    if picks.is_empty() { return None; }
    picks.sort_by(|a, b| b.0.partial_cmp(&a.0).unwrap());
    let mut chosen: Vec<(usize, String, usize)> = Vec::new();
    let mut seen: HashSet<String> = HashSet::new();
    let mut citations: Vec<serde_json::Value> = Vec::new();
    for (_sc, sentence, rank) in picks {
        let key = sentence.to_lowercase().chars().take(100).collect::<String>();
        if seen.contains(&key) { continue; }
        if chosen.iter().any(|(_, _, r)| *r == rank) { continue; }
        seen.insert(key);
        chosen.push((0, sentence.clone(), rank));
        let doc = &docs[rank];
        citations.push(serde_json::json!({"title": doc.title, "url": doc.url, "domain": doc.domain}));
        if chosen.len() == 2 { break; }
    }
    if chosen.is_empty() { return None; }
    let text = chosen.iter().enumerate().map(|(i, (_, sentence, _))| {
        if sentence.ends_with('…') || sentence.ends_with("...") {
            format!("{}… [{}]", sentence.trim_end_matches(|c: char| c == '…' || c == '.').trim_end(), i + 1)
        } else {
            format!("{} [{}]", sentence.trim_end(), i + 1)
        }
    }).collect::<Vec<_>>().join(" ");
    Some(serde_json::json!({
        "text": text,
        "citations": citations,
        "kind": "index",
        "label": "Prism",
        "note": "Selected from Prism's own web index. Open the linked pages to check details."
    }))
}
pub fn search(query: &str, limit: usize, index: Option<Index>) -> serde_json::Value {
    let started = std::time::Instant::now();
    let index = index.or_else(|| load_index(&index_path()));
    let index = match index {
        Some(i) if !i.docs.is_empty() => i,
        _ => {
            return serde_json::json!({
                "query": query, "results": [], "total": 0, "answer": null,
                "suggestion": null, "took_ms": 0.0
            });
        }
    };
    let results = search_index(query, limit, &index);
    let parsed = parse_query(query);
    let suggestion = suggest(query, &index);
    let mut corrected_query: Option<String> = None;
    let mut results = results;
    if results.is_empty() {
        if let Some(sug) = &suggestion {
            if sug != query {
                let corrected_results = search_index(sug, limit, &index);
                if !corrected_results.is_empty() {
                    results = corrected_results;
                    if parsed.pairs.len() <= 1 {
                        corrected_query = Some(sug.clone());
                    }
                }
            }
        }
    }
    let answer = if let Some(cq) = &corrected_query {
        extractive_answer(cq, &results)
    } else {
        extractive_answer(query, &results)
    };
    let suggestion = if corrected_query.is_some() { None } else { suggestion };
    let took_ms = (started.elapsed().as_secs_f64() * 1000.0 * 10.0).round() / 10.0;
    serde_json::json!({
        "query": query,
        "results": results,
        "total": results.len(),
        "answer": answer,
        "suggestion": suggestion,
        "corrected_query": corrected_query,
        "original_query": if corrected_query.is_some() { Some(query) } else { None },
        "took_ms": took_ms
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::indexer;

    fn make_page(url: &str, title: &str, description: &str, text: &str) -> indexer::CrawlPage {
        indexer::CrawlPage {
            url: url.to_string(),
            title: title.to_string(),
            description: description.to_string(),
            text: text.to_string(),
            domain: crate::indexer::url_domain(url),
            ..Default::default()
        }
    }

    fn build_index(pages: &[indexer::CrawlPage]) -> Index {
        indexer::build_index(pages)
    }

    #[test]
    fn stemmer_standard_examples() {
        let cases = [("caresses","caress"),("ponies","poni"),("cats","cat"),("agreed","agre"),
            ("meeting","meet"),("conditional","condit"),("goodness","good"),("allowance","allow")];
        for (w, exp) in cases {
            assert_eq!(crate::stemmer::stem(w), exp, "stem({})", w);
        }
    }

    #[test]
    fn hi_matches_only_whole_word() {
        let pages = vec![
            make_page("https://example.org/hi", "Hi greeting", "Hi is a friendly greeting used to say hello to people.", "Say hi when you meet people. Hi there!"),
            make_page("https://example.org/say", "Say hi to friends", "This page says hi to friends and greets people.", "Say hi to your friends today."),
            make_page("https://example.org/his", "His story", "This is his book about history.", "His high hopes and his family history."),
            make_page("https://example.org/high", "High mountain", "A high peak with history.", "High altitude and his ambition."),
            make_page("https://example.org/buddhist", "Buddhist festival", "Buddhist community and its history.", "Buddhist traditions and his teachings."),
        ];
        let index = build_index(&pages);
        let res = search("hi", 10, Some(index));
        let titles: Vec<String> = res["results"].as_array().unwrap().iter().map(|d| d["title"].as_str().unwrap().to_string()).collect();
        assert!(titles.contains(&"Hi greeting".to_string()) || titles.contains(&"Say hi to friends".to_string()));
        for bad in ["His story", "High mountain", "Buddhist festival"] {
            assert!(!titles.contains(&bad.to_string()), "should not contain {}", bad);
        }
    }

    #[test]
    fn no_exact_whole_word_match_returns_empty() {
        let pages = vec![
            make_page("https://example.org/high", "High mountain", "A high peak with history and his ambition.", "High altitude, his hopes, and history matter."),
        ];
        let index = build_index(&pages);
        let res = search("hi", 5, Some(index));
        assert_eq!(res["results"].as_array().unwrap().len(), 0);
    }

    #[test]
    fn multi_word_requires_all_terms() {
        let pages = vec![
            make_page("https://example.org/hi", "Hi greeting", "Hi is a friendly greeting.", "Say hi."),
            make_page("https://example.org/friends", "Hi friends page", "Hi friends, say hi to friends.", "Hi friends and hi friends again."),
        ];
        let index = build_index(&pages);
        let res = search("hi friends", 10, Some(index));
        let titles: Vec<String> = res["results"].as_array().unwrap().iter().map(|d| d["title"].as_str().unwrap().to_string()).collect();
        assert!(titles.contains(&"Hi friends page".to_string()));
    }

    #[test]
    fn python_search_ranks_python_first() {
        let pages = vec![
            make_page("https://en.wikipedia.org/wiki/Python_(programming_language)", "Python (programming language)", "Python is a high-level programming language that emphasizes code readability and simplicity.", "Python is used for machine learning, web development and scripting. Python was created by Guido van Rossum."),
            make_page("https://en.wikipedia.org/wiki/Python_(genus)", "Python (genus)", "Python is a genus of large snakes found in Africa and Asia.", "A python is a nonvenomous snake that kills prey by constriction."),
            make_page("https://animals.example/boa", "Boa constrictor", "The boa constrictor is a large snake found in the Americas.", "Boa constrictors are snakes that kill prey by constriction."),
            make_page("https://en.wikipedia.org/wiki/Java_(programming_language)", "Java (programming language)", "Java is a high-level programming language developed by Sun Microsystems.", "Java is a compiled programming language used for machine learning tools and web services."),
        ];
        let index = build_index(&pages);
        let res = search("python programming language", 5, Some(index));
        assert_eq!(res["results"][0]["title"].as_str().unwrap(), "Python (programming language)");
    }

    #[test]
    fn exact_url_query_ranks_that_page_first() {
        let pages = vec![
            make_page("https://community.example/", "Example home", "Example home page. Read about the community, events and news for members.", "Welcome to the community. The community has events and news for every member."),
            make_page("https://community.example/community/", "Our Community", "Community page with events, groups and news for example members.", "Find the community events, groups and news for example members."),
        ];
        let index = build_index(&pages);
        let res = search("https://community.example/community/", 5, Some(index));
        assert_eq!(res["results"][0]["url"].as_str().unwrap(), "https://community.example/community/");
    }

    }
