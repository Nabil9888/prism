mod engine;
mod indexer;
mod parser;
mod server;
mod stemmer;

use std::env;

fn main() {
    let args: Vec<String> = env::args().collect();
    if args.len() > 1 && args[1] == "serve" {
        let port: u16 = env::var("PORT").ok().and_then(|p| p.parse().ok()).unwrap_or(8000);
        let rt = tokio::runtime::Runtime::new().unwrap();
        rt.block_on(server::run(port));
    } else if args.len() > 1 && args[1] == "index" {
        // read crawl-data.json and build index
        let input = args.get(2).map(|s| s.as_str()).unwrap_or("crawl-data.json");
        let out = args.get(3).map(|s| s.as_str()).unwrap_or("prism-index.json");
        let data = std::fs::read_to_string(input).expect("read crawl data");
        let v: serde_json::Value = serde_json::from_str(&data).expect("json");
        let pages: Vec<indexer::CrawlPage> = serde_json::from_value(v.get("pages").cloned().unwrap_or(serde_json::json!([]))).unwrap_or_default();
        let index = indexer::build_index(&pages);
        indexer::save_index(&index, out).expect("save index");
        println!("Indexed {} pages, {} terms -> {}", index.docs.len(), index.postings.len(), out);
    } else {
        println!("prism {}", env!("CARGO_PKG_VERSION"));
        println!("Usage: prism serve | prism index <crawl-data.json> <out.json>");
    }
}
