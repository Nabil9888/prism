(function () {
  'use strict';
  const SUPPORTED = ['en', 'bn', 'hi', 'es', 'fr', 'ar', 'ur', 'he', 'zh'];
  const RTL = new Set(['ar', 'ur', 'he']);
  let current = 'en';
  let dict = {};

  function detectLanguage() {
    const params = new URLSearchParams(location.search);
    const fromQuery = params.get('ui');
    if (fromQuery && SUPPORTED.includes(fromQuery)) return fromQuery;
    try {
      const saved = localStorage.getItem('prism-ui-lang');
      if (saved && SUPPORTED.includes(saved)) return saved;
    } catch {}
    const nav = navigator.languages || [navigator.language || 'en'];
    for (const entry of nav) {
      const code = String(entry).slice(0, 2).toLowerCase();
      if (SUPPORTED.includes(code)) return code;
    }
    return 'en';
  }

  async function load(lang) {
    try {
      const response = await fetch('i18n/' + lang + '.json');
      const data = await response.json();
      if (!data || !data.strings) throw new Error('bad locale');
      return data;
    } catch {
      const response = await fetch('i18n/en.json');
      return response.json();
    }
  }

  function apply() {
    document.documentElement.lang = current;
    document.documentElement.dir = RTL.has(current) ? 'rtl' : 'ltr';
    document.querySelectorAll('[data-i18n]').forEach(node => {
      const key = node.getAttribute('data-i18n');
      const value = dict[key];
      if (typeof value === 'string') node.textContent = value;
    });
    document.querySelectorAll('[data-i18n-placeholder]').forEach(node => {
      const key = node.getAttribute('data-i18n-placeholder');
      const value = dict[key];
      if (typeof value === 'string') node.setAttribute('placeholder', value);
    });
    document.querySelectorAll('[data-i18n-aria-label]').forEach(node => {
      const key = node.getAttribute('data-i18n-aria-label');
      const value = dict[key];
      if (typeof value === 'string') node.setAttribute('aria-label', value);
    });
  }

  async function setLanguage(lang) {
    if (!SUPPORTED.includes(lang)) lang = 'en';
    current = lang;
    const data = await load(lang);
    dict = (data && data.strings) || {};
    try { localStorage.setItem('prism-ui-lang', lang); } catch {}
    apply();
  }

  function buildSwitcher() {
    const select = document.createElement('select');
    select.id = 'lang-switcher';
    select.setAttribute('aria-label', 'Language');
    SUPPORTED.forEach(code => {
      const option = document.createElement('option');
      option.value = code;
      option.textContent = code.toUpperCase();
      select.appendChild(option);
    });
    // populate native names asynchronously
    Promise.all(SUPPORTED.map(async code => {
      try {
        const data = await load(code);
        return {code, name: data.nativeName || code};
      } catch {
        return {code, name: code};
      }
    })).then(list => {
      list.forEach(item => {
        const opt = select.querySelector('option[value="' + item.code + '"]');
        if (opt) opt.textContent = item.name;
      });
    });
    select.value = current;
    select.addEventListener('change', () => setLanguage(select.value));
    const container = document.getElementById('lang-switcher-wrap');
    if (container) container.appendChild(select);
  }

  async function init() {
    current = detectLanguage();
    await setLanguage(current);
    buildSwitcher();
  }

  window.PrismI18n = { init, setLanguage, t: key => dict[key] || key, lang: () => current };
  document.addEventListener('DOMContentLoaded', init);
})();
