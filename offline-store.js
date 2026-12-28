(function () {
  'use strict';

  const DB_NAME = 'prism-offline';
  const DB_VERSION = 1;
  const INDEX_STORE = 'index';
  const PAGES_STORE = 'cached-pages';
  const CAP_BYTES = 20 * 1024 * 1024;

  function openDB() {
    return new Promise((resolve, reject) => {
      if (!('indexedDB' in window)) { reject(new Error('IndexedDB not supported')); return; }
      const request = indexedDB.open(DB_NAME, DB_VERSION);
      request.onupgradeneeded = event => {
        const db = event.target.result;
        if (!db.objectStoreNames.contains(INDEX_STORE)) {
          db.createObjectStore(INDEX_STORE, { keyPath: 'key' });
        }
        if (!db.objectStoreNames.contains(PAGES_STORE)) {
          const store = db.createObjectStore(PAGES_STORE, { keyPath: 'url' });
          store.createIndex('saved_at', 'saved_at', { unique: false });
        }
      };
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error);
    });
  }

  function withStore(storeName, mode, callback) {
    return openDB().then(db => new Promise((resolve, reject) => {
      const tx = db.transaction(storeName, mode);
      const store = tx.objectStore(storeName);
      let result;
      try { result = callback(store, resolve, reject); } catch (error) { reject(error); }
      tx.oncomplete = () => { db.close(); };
      tx.onerror = () => { db.close(); reject(tx.error); };
      return result;
    }));
  }

  const api = {
    async saveIndex(index) {
      const raw = JSON.stringify(index);
      return withStore(INDEX_STORE, 'readwrite', (store, resolve, reject) => {
        const req = store.put({ key: 'prism-index', raw, saved_at: Date.now() });
        req.onsuccess = () => resolve(true);
        req.onerror = () => reject(req.error);
      });
    },
    async getIndex() {
      return withStore(INDEX_STORE, 'readonly', (store, resolve, reject) => {
        const req = store.get('prism-index');
        req.onsuccess = () => {
          const row = req.result;
          if (!row) { resolve(null); return; }
          try { resolve({ index: JSON.parse(row.raw), saved_at: row.saved_at }); }
          catch { resolve(null); }
        };
        req.onerror = () => reject(req.error);
      });
    },
    async savePage(page) {
      const url = String(page && page.url || '').trim();
      if (!url) throw new Error('Missing URL');
      const text = String(page.text || '');
      const record = {
        url,
        title: String(page.title || url),
        text,
        headings: String(page.headings || ''),
        saved_at: Date.now(),
        byte_size: new Blob([text]).size
      };
      // Evict oldest if over cap.
      const pages = await this.listPages();
      let total = pages.reduce((sum, item) => sum + (item.byte_size || 0), 0);
      const existing = pages.find(item => item.url === url);
      if (existing) total -= existing.byte_size || 0;
      const sorted = pages.filter(item => item.url !== url).sort((a, b) => a.saved_at - b.saved_at);
      while (total + record.byte_size > CAP_BYTES && sorted.length) {
        const old = sorted.shift();
        await this.deletePage(old.url);
        total -= old.byte_size || 0;
      }
      return withStore(PAGES_STORE, 'readwrite', (store, resolve, reject) => {
        const req = store.put(record);
        req.onsuccess = () => resolve(record);
        req.onerror = () => reject(req.error);
      });
    },
    async getPage(url) {
      return withStore(PAGES_STORE, 'readonly', (store, resolve, reject) => {
        const req = store.get(String(url || ''));
        req.onsuccess = () => resolve(req.result || null);
        req.onerror = () => reject(req.error);
      });
    },
    async listPages() {
      return withStore(PAGES_STORE, 'readonly', (store, resolve, reject) => {
        const req = store.getAll();
        req.onsuccess = () => resolve(req.result || []);
        req.onerror = () => reject(req.error);
      });
    },
    async deletePage(url) {
      return withStore(PAGES_STORE, 'readwrite', (store, resolve, reject) => {
        const req = store.delete(String(url || ''));
        req.onsuccess = () => resolve(true);
        req.onerror = () => reject(req.error);
      });
    },
    async clearAll() {
      await withStore(INDEX_STORE, 'readwrite', (store, resolve, reject) => {
        const req = store.clear();
        req.onsuccess = () => resolve(true);
        req.onerror = () => reject(req.error);
      });
      return withStore(PAGES_STORE, 'readwrite', (store, resolve, reject) => {
        const req = store.clear();
        req.onsuccess = () => resolve(true);
        req.onerror = () => reject(req.error);
      });
    },
    async estimateStorage() {
      if (navigator.storage && typeof navigator.storage.estimate === 'function') {
        try { return await navigator.storage.estimate(); } catch {}
      }
      return null;
    },
    CAP_BYTES
  };

  window.PrismOfflineStore = api;
})();
