//! HTML page parser: readable text, metadata, canonical URLs and links.

use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct Page {
    pub url: String,
    pub title: String,
    pub og_title: String,
    pub description: String,
    pub published: String,
    pub robots: String,
    pub canonical: String,
    pub language: String,
    pub site_name: String,
    pub favicon: String,
    pub headings: Vec<String>,
    pub text: String,
    pub main_text: String,
    pub links: Vec<String>,
}



