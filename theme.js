(function () {
  const STORAGE_KEY = 'prism-theme';
  const root = document.documentElement;
  const media = window.matchMedia ? window.matchMedia('(prefers-color-scheme: dark)') : null;
  let preference = 'system';
  try {
    const saved = localStorage.getItem(STORAGE_KEY);
    if (saved === 'light' || saved === 'dark') preference = saved;
  } catch {}

  const systemTheme = () => media && media.matches ? 'dark' : 'light';
  const effectiveTheme = () => preference === 'system' ? systemTheme() : preference;

  function updateMeta(theme) {
    const meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.setAttribute('content', theme === 'dark' ? '#192F52' : '#F8FAFC');
  }

  function applyTheme() {
    const theme = effectiveTheme();
    if (preference === 'system') delete root.dataset.theme;
    else root.dataset.theme = preference;
    updateMeta(theme);
    document.dispatchEvent(new CustomEvent('prism-theme-change', {detail: {theme, preference}}));
  }

  function setTheme(next) {
    if (next !== 'light' && next !== 'dark' && next !== 'system') return preference;
    preference = next;
    try {
      if (next === 'system') localStorage.removeItem(STORAGE_KEY);
      else localStorage.setItem(STORAGE_KEY, next);
    } catch {}
    applyTheme();
    return preference;
  }

  function toggleTheme() {
    setTheme(effectiveTheme() === 'dark' ? 'light' : 'dark');
    return effectiveTheme();
  }

  if (media) {
    const handleSystemChange = () => {
      if (preference === 'system') applyTheme();
    };
    if (media.addEventListener) media.addEventListener('change', handleSystemChange);
    else if (media.addListener) media.addListener(handleSystemChange);
  }

  window.prismTheme = {
    get preference() { return preference; },
    get theme() { return effectiveTheme(); },
    set: setTheme,
    toggle: toggleTheme
  };

  applyTheme();
})();
