//! Porter stemmer (Martin Porter, 1980), standard library only.
//!
//! A small suffix stripper that maps related words (for example "running",
//! "runs" and "runner") closer together. The same algorithm runs in the browser
//! (static-search.js) so both sides build and read the same posting keys.

pub const VOWELS: &str = "aeiou";

#[derive(Default)]
pub struct PorterStemmer {
    b: Vec<char>,
    k: usize,
    j: usize,
}

impl PorterStemmer {
    pub fn new() -> Self {
        Self::default()
    }

    fn cons(&self, i: usize) -> bool {
        if i >= self.b.len() {
            return false;
        }
        let c = self.b[i];
        if VOWELS.contains(c) {
            return false;
        }
        if c == 'y' {
            if i == 0 {
                return true;
            }
            return !self.cons(i - 1);
        }
        true
    }

    fn m(&self) -> usize {
        let mut n = 0;
        let mut i = 0;
        loop {
            if i > self.j {
                return n;
            }
            if !self.cons(i) {
                break;
            }
            i += 1;
        }
        i += 1;
        loop {
            loop {
                if i > self.j {
                    return n;
                }
                if self.cons(i) {
                    break;
                }
                i += 1;
            }
            i += 1;
            n += 1;
            loop {
                if i > self.j {
                    return n;
                }
                if !self.cons(i) {
                    break;
                }
                i += 1;
            }
            i += 1;
        }
    }

    fn vowel_in_stem(&self) -> bool {
        (0..=self.j).any(|i| !self.cons(i))
    }

    fn doublec(&self, j: usize) -> bool {
        if j < 1 || j >= self.b.len() || self.b[j] != self.b[j - 1] {
            return false;
        }
        self.cons(j)
    }

    fn cvc(&self, i: usize) -> bool {
        if i < 2 || !self.cons(i) || self.cons(i - 1) || !self.cons(i - 2) {
            return false;
        }
        !matches!(self.b[i], 'w' | 'x' | 'y')
    }

    fn ends(&mut self, s: &str) -> bool {
        let chars: Vec<char> = s.chars().collect();
        let length = chars.len();
        if length == 0 || length > self.k + 1 {
            return false;
        }
        if self.b.is_empty() || self.b[self.k] != chars[length - 1] {
            return false;
        }
        if length > self.k + 1 {
            return false;
        }
        let start = self.k + 1 - length;
        if start > self.k || start >= self.b.len() {
            return false;
        }
        if self.b[start..=self.k] != chars[..] {
            return false;
        }
        self.j = self.k + 1 - length - 1;
        true
    }

    fn setto(&mut self, s: &str) {
        let chars: Vec<char> = s.chars().collect();
        let mut new: Vec<char> = self.b[..self.j + 1].to_vec();
        new.extend_from_slice(&chars);
        new.extend_from_slice(&self.b[self.k + 1..]);
        self.b = new;
        self.k = self.j + chars.len();
    }

    fn r(&mut self, s: &str) {
        if self.m() > 0 {
            self.setto(s);
        }
    }

    fn step1ab(&mut self) {
        if self.k < self.b.len() && self.b[self.k] == 's' {
            if self.ends("sses") {
                if self.k >= 2 { self.k -= 2; }
            } else if self.ends("ies") {
                self.setto("i");
            } else if self.k >= 1 && self.b[self.k - 1] != 's' {
                self.k -= 1;
            }
        }
        if self.ends("eed") {
            if self.m() > 0 {
                if self.k > 0 { self.k -= 1; }
            }
        } else if (self.ends("ed") || self.ends("ing")) && self.vowel_in_stem() {
            self.k = self.j;
            if self.ends("at") {
                self.setto("ate");
            } else if self.ends("bl") {
                self.setto("ble");
            } else if self.ends("iz") {
                self.setto("ize");
            } else if self.doublec(self.k) {
                if self.k > 0 { self.k -= 1; }
                if self.k < self.b.len() && matches!(self.b[self.k], 'l' | 's' | 'z') {
                    self.k += 1;
                }
            } else if self.m() == 1 && self.cvc(self.k) {
                self.setto("e");
            }
        }
    }

    fn step1c(&mut self) {
        if self.ends("y") && self.vowel_in_stem() {
            if self.k < self.b.len() {
                self.b[self.k] = 'i';
            }
        }
    }

    fn step2(&mut self) {
        if self.k < 1 {
            return;
        }
        let ch = self.b[self.k - 1];
        match ch {
            'a' => {
                if self.ends("ational") {
                    self.r("ate");
                } else if self.ends("tional") {
                    self.r("tion");
                }
            }
            'c' => {
                if self.ends("enci") {
                    self.r("ence");
                } else if self.ends("anci") {
                    self.r("ance");
                }
            }
            'e' => {
                if self.ends("izer") {
                    self.r("ize");
                }
            }
            'l' => {
                if self.ends("bli") {
                    self.r("ble");
                } else if self.ends("alli") {
                    self.r("al");
                } else if self.ends("entli") {
                    self.r("ent");
                } else if self.ends("eli") {
                    self.r("e");
                } else if self.ends("ousli") {
                    self.r("ous");
                }
            }
            'o' => {
                if self.ends("ization") {
                    self.r("ize");
                } else if self.ends("ation") {
                    self.r("ate");
                } else if self.ends("ator") {
                    self.r("ate");
                }
            }
            's' => {
                if self.ends("alism") {
                    self.r("al");
                } else if self.ends("iveness") {
                    self.r("ive");
                } else if self.ends("fulness") {
                    self.r("ful");
                } else if self.ends("ousness") {
                    self.r("ous");
                }
            }
            't' => {
                if self.ends("aliti") {
                    self.r("al");
                } else if self.ends("iviti") {
                    self.r("ive");
                } else if self.ends("biliti") {
                    self.r("ble");
                }
            }
            'g' => {
                if self.ends("logi") {
                    self.r("log");
                }
            }
            _ => {}
        }
    }

    fn step3(&mut self) {
        if self.b.is_empty() {
            return;
        }
        let ch = self.b[self.k];
        match ch {
            'e' => {
                if self.ends("icate") {
                    self.r("ic");
                } else if self.ends("ative") {
                    self.r("");
                } else if self.ends("alize") {
                    self.r("al");
                }
            }
            'i' => {
                if self.ends("iciti") {
                    self.r("ic");
                }
            }
            'l' => {
                if self.ends("ical") {
                    self.r("ic");
                } else if self.ends("ful") {
                    self.r("");
                }
            }
            's' => {
                if self.ends("ness") {
                    self.r("");
                }
            }
            _ => {}
        }
    }

    fn step4(&mut self) {
        if self.k < 1 {
            return;
        }
        if self.b.is_empty() {
            return;
        }
        let ch = self.b[self.k - 1];
        let ok = match ch {
            'a' => self.ends("al"),
            'c' => self.ends("ance") || self.ends("ence"),
            'e' => self.ends("er"),
            'i' => self.ends("ic"),
            'l' => self.ends("able") || self.ends("ible"),
            'n' => {
                if self.ends("ant")
                    || self.ends("ement")
                    || self.ends("ment")
                    || self.ends("ent")
                {
                    true
                } else if self.ends("ion") && self.j < self.b.len() && matches!(self.b[self.j], 's' | 't') {
                    true
                } else {
                    false
                }
            }
            'o' => {
                if self.ends("ion") && self.j < self.b.len() && matches!(self.b[self.j], 's' | 't') {
                    true
                } else {
                    self.ends("ou")
                }
            }
            's' => self.ends("ism"),
            't' => self.ends("ate") || self.ends("iti"),
            'u' => self.ends("ous"),
            'v' => self.ends("ive"),
            'z' => self.ends("ize"),
            _ => false,
        };
        if !ok {
            return;
        }
        if self.m() > 1 {
            self.k = self.j;
        }
    }

    fn step5(&mut self) {
        self.j = self.k;
        if !self.b.is_empty() && self.k < self.b.len() && self.b[self.k] == 'e' {
            let a = self.m();
            if a > 1 || (a == 1 && !self.cvc(self.k - 1)) {
                self.k -= 1;
            }
        }
        if self.k > 0 && self.k < self.b.len() && self.b[self.k] == 'l' && self.doublec(self.k) && self.m() > 1 {
            self.k -= 1;
        }
    }

    pub fn stem(&mut self, word: &str) -> String {
        let word = word.to_lowercase();
        if word.chars().count() <= 3 {
            return word;
        }
        self.b = word.chars().collect();
        self.k = self.b.len() - 1;
        self.j = 0;
        self.step1ab();
        self.step1c();
        self.step2();
        self.step3();
        self.step4();
        self.step5();
        self.b[..=self.k].iter().collect()
    }
}

pub fn stem(word: &str) -> String {
    PorterStemmer::new().stem(word)
}
