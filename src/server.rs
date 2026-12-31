//! HTTP server.

use crate::engine;
use axum::{
    extract::Query,
    response::{Html, IntoResponse, Json},
    routing::get,
    Router,
};
use serde::Deserialize;
use std::net::SocketAddr;

#[derive(Deserialize)]
struct SearchParams {
    q: Option<String>,
    limit: Option<usize>,
}

#[derive(Deserialize)]
struct AcParams {
    q: Option<String>,
}

pub async fn run(port: u16) {
    let app = Router::new()
        .route("/", get(index_handler))
        .route("/api/search", get(search_handler))
        .route("/api/autocomplete", get(autocomplete_handler))
        .route("/api/status", get(status_handler));

    let addr = SocketAddr::from(([127, 0, 0, 1], port));
    println!("Prism listening on http://{}", addr);
    let listener = tokio::net::TcpListener::bind(addr).await.unwrap();
    axum::serve(listener, app).await.unwrap();
}

async fn index_handler() -> impl IntoResponse {
    let html = std::fs::read_to_string("index.html").unwrap_or_else(|_| "<h1>Prism</h1>".to_string());
    Html(html)
}

async fn search_handler(Query(params): Query<SearchParams>) -> impl IntoResponse {
    let q = params.q.unwrap_or_default();
    let limit = params.limit.unwrap_or(10).clamp(1, 100);
    let result = engine::search(&q, limit, None);
    Json(result)
}

async fn autocomplete_handler(Query(params): Query<AcParams>) -> impl IntoResponse {
    let q = params.q.unwrap_or_default();
    let index = engine::load_index(&engine::index_path());
    let s = match index {
        Some(idx) => engine::complete(&q, 8, &idx),
        None => vec![],
    };
    Json(serde_json::json!({"suggestions": s}))
}

async fn status_handler() -> impl IntoResponse {
    let index = engine::load_index(&engine::index_path());
    let (pages, terms) = match index {
        Some(i) => (i.docs.len(), i.postings.len()),
        None => (0, 0),
    };
    Json(serde_json::json!({"engine": "prism-rust", "pages": pages, "terms": terms}))
}
