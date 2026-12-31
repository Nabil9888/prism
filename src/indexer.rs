//! Indexer: inverted index + PageRank.

use crate::engine::{Doc, Index};
use crate::parser::Page;
use crate::stemmer;
use serde::{Deserialize, Serialize};
use std::collections::{HashMap, HashSet};

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct CrawlPage {
    #[serde(default)]
    pub url: String,
    #[serde(default)]
    pub title: String,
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
    pub links: Vec<String>,
    #[serde(default)]
    pub domain: String,
}

impl From<Page> for CrawlPage {
    fn from(p: Page) -> Self {
        let domain = url_domain(&p.url);
        let headings = if p.headings.is_empty() { None } else { Some(serde_json::json!(p.headings)) };
        CrawlPage {
            url: p.url, title: p.title, description: p.description, text: p.text,
            headings, published: p.published, fetched_at: String::new(), language: p.language,
            site_name: p.site_name, favicon: p.favicon, links: p.links, domain,
        }
    }
}

pub fn url_domain(url: &str) -> String {
    // simple domain extraction
    let s = url.trim();
    let s = s.strip_prefix("https://").or_else(|| s.strip_prefix("http://")).unwrap_or(s);
    let s = s.split('/').next().unwrap_or(s);
    let s = s.split(':').next().unwrap_or(s);
    s.to_lowercase()
}

const STOP_WORDS: &[&str] = &[
    "a","an","and","are","as","at","be","best","by","can","do","does","for","from","how","i","in","is","it","me","my","of","on","or","please","tell","that","the","their","this","to","top","was","what","when","where","which","who","whom","why","will","with","would","you","your","about","above","after","again","also","any","before","below","between","down","during","each","every","here","into","just","more","most","not","off","out","over","some","than","then","there","through","under","up","very",
];

fn is_stop(w: &str) -> bool {
    STOP_WORDS.contains(&w)
}

fn words(text: &str) -> Vec<String> {
    let re = regex::Regex::new(r"(?u)[\p{L}\p{N}_]+(?:\+\+|#)?").unwrap();
    re.find_iter(&text.to_lowercase()).map(|m| m.as_str().to_string()).collect()
}

pub fn tokenize(text: &str) -> Vec<String> {
    words(text).into_iter().filter(|w| !is_stop(w)).map(|w| stemmer::stem(&w)).collect()
}

pub fn build_index(pages: &[CrawlPage]) -> Index {
    // filter stubs (< 40 chars)
    let mut docs: Vec<CrawlPage> = pages.iter().filter(|p| {
        let content = format!("{} {}", p.title, p.text);
        content.chars().count() >= 40
    }).cloned().collect();

    // domain field ensure
    for d in docs.iter_mut() {
        if d.domain.is_empty() { d.domain = url_domain(&d.url); }
    }

    let n = docs.len();
    // url -> doc index
    let mut url_to_idx: HashMap<String, usize> = HashMap::new();
    for (i, d) in docs.iter().enumerate() { url_to_idx.insert(d.url.clone(), i); }

    // link graph for pagerank
    let mut outlinks: Vec<Vec<usize>> = vec![vec![]; n];
    for (i, d) in docs.iter().enumerate() {
        for link in &d.links {
            if let Some(&j) = url_to_idx.get(link) {
                if j != i { outlinks[i].push(j); }
            }
        }
    }

    // pagerank
    let mut rank = vec![1.0 / n.max(1) as f64; n];
    if n > 0 {
        let damping = 0.85;
        for _ in 0..50 {
            let mut newr = vec![(1.0 - damping) / n as f64; n];
            for i in 0..n {
                let deg = outlinks[i].len();
                if deg == 0 { continue; }
                let share = rank[i] / deg as f64;
                for &j in &outlinks[i] {
                    newr[j] += damping * share;
                }
            }
            rank = newr;
        }
    }
    // normalize to 0..1-ish (keep raw)
    let maxr = rank.iter().cloned().fold(0.0_f64, f64::max).max(1e-12);
    for r in rank.iter_mut() { *r /= maxr; }

    // build inverted index
    // term -> list of (doc_id, title_tf, body_tf)
    let mut postings: HashMap<String, Vec<(usize, f64, f64)>> = HashMap::new();
    let mut lengths: Vec<f64> = vec![0.0; n];
    for (i, d) in docs.iter().enumerate() {
        // title tokens (raw stemmed)
        let title_tokens = tokenize(&d.title);
        let body_text = format!("{} {} {}", d.description, d.text, d.headings.as_ref().map(|h| h.to_string()).unwrap_or_default());
        let body_tokens = tokenize(&body_text);
        lengths[i] = (title_tokens.len() + body_tokens.len()) as f64;
        // count tf
        let mut title_counts: HashMap<String, usize> = HashMap::new();
        for t in &title_tokens { *title_counts.entry(t.clone()).or_insert(0) += 1; }
        let mut body_counts: HashMap<String, usize> = HashMap::new();
        for t in &body_tokens { *body_counts.entry(t.clone()).or_insert(0) += 1; }
        let all_terms: HashSet<String> = title_counts.keys().cloned().chain(body_counts.keys().cloned()).collect();
        for term in all_terms {
            let tt = *title_counts.get(&term).unwrap_or(&0) as f64;
            let bt = *body_counts.get(&term).unwrap_or(&0) as f64;
            postings.entry(term).or_default().push((i, tt, bt));
        }
    }

    // lexicon: stem -> most common word
    let mut lexicon: HashMap<String, String> = HashMap::new();
    // simple: map stem to itself
    for term in postings.keys() { lexicon.insert(term.clone(), term.clone()); }

    // build engine::Doc list
    let mut engine_docs: Vec<Doc> = Vec::new();
    for (i, d) in docs.iter().enumerate() {
        let headings_val = d.headings.clone();
        let mut doc = Doc::default();
        doc.id = Some(i);
        doc.doc_id = Some(i);
        doc.title = d.title.clone();
        doc.url = d.url.clone();
        doc.domain = d.domain.clone();
        doc.description = d.description.clone();
        doc.text = d.text.clone();
        doc.headings = headings_val;
        doc.published = d.published.clone();
        doc.fetched_at = d.fetched_at.clone();
        doc.language = d.language.clone();
        doc.site_name = d.site_name.clone();
        doc.favicon = d.favicon.clone();
        doc.authority = rank[i];
        doc.pagerank = rank[i];
        engine_docs.push(doc);
    }

    // convert postings to engine PostingEntry (Triple)
    let mut engine_postings: HashMap<String, Vec<crate::engine::PostingEntry>> = HashMap::new();
    for (term, list) in postings {
        engine_postings.insert(term, list.into_iter().map(|(id, t, b)| crate::engine::PostingEntry::Triple(id, t, b)).collect());
    }

    Index {
        docs: engine_docs,
        postings: engine_postings,
        lengths,
        lexicon,
    }
}

pub fn save_index(index: &Index, path: &str) -> std::io::Result<()> {
    let json = serde_json::to_string_pretty(index).map_err(|e| std::io::Error::new(std::io::ErrorKind::Other, e))?;
    std::fs::write(path, json)
}
