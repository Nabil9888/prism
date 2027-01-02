/* Static-host fallback: live search, weather and math in the browser when /api/search is not available. */
(function () {
  'use strict';

  const has = (object, key) => Object.prototype.hasOwnProperty.call(object, key);
  const escapeRegExp = value => String(value).replace(/[.*+?^${}()|[\]\\]/g, '\\$&');

  const STOP_WORDS = new Set([
    'a', 'an', 'and', 'are', 'as', 'at', 'be', 'best', 'by', 'can', 'do', 'does', 'for', 'from',
    'how', 'i', 'in', 'is', 'it', 'me', 'my', 'of', 'on', 'or', 'please', 'tell', 'that', 'the',
    'their', 'this', 'to', 'top', 'was', 'what', 'when', 'where', 'which', 'who', 'whom', 'why',
    'will', 'with', 'would', 'you', 'your', 'about', 'above', 'after', 'again', 'also', 'any',
    'before', 'below', 'between', 'down', 'during', 'each', 'every', 'here', 'into', 'just', 'more',
    'most', 'not', 'off', 'out', 'over', 'some', 'than', 'then', 'there', 'through', 'under', 'up', 'very'
  ]);
  const ANSWER_PREFIXES = /^(what(?:'s| is| are)|who (?:is|was|are|were)|define|meaning of|tell me about|explain|calculate|compute|solve)\b[\s:]*/i;
  const WEATHER_RE = /\b(weather|forecast|temperature|how (?:hot|cold)|raining|rain|snowing|snow)\b/i;
  const DICTIONARY_API = 'https://api.opendictionary.dev/api/v2/entries/en/';
  const MULTI_DICTIONARY_API = 'https://freedictionaryapi.com/api/v1/entries/';
  const DICTIONARY_AI_URL = 'https://prism-dict.arefin-nabil-988.workers.dev/api/dictionary';
  const OVERVIEW_URL = 'https://prism-dict.arefin-nabil-988.workers.dev/api/overview';
  const REDDIT_URL = 'https://prism-dict.arefin-nabil-988.workers.dev/api/reddit';
  const DICTIONARY_LANGUAGES = {
    en: {name: 'English', native: 'English'},
    bn: {name: 'Bangla', native: 'বাংলা'},
    hi: {name: 'Hindi', native: 'हिन्दी'},
    zh: {name: 'Chinese', native: '中文'},
    es: {name: 'Spanish', native: 'Español'},
    fr: {name: 'French', native: 'Français'},
    ar: {name: 'Arabic', native: 'العربية'},
    ru: {name: 'Russian', native: 'Русский'},
    pt: {name: 'Portuguese', native: 'Português'},
    ur: {name: 'Urdu', native: 'اردو'},
    id: {name: 'Indonesian', native: 'Indonesia'},
    de: {name: 'German', native: 'Deutsch'},
    ja: {name: 'Japanese', native: '日本語'},
    mr: {name: 'Marathi', native: 'मराठी'},
    te: {name: 'Telugu', native: 'తెలుగు'},
    tr: {name: 'Turkish', native: 'Türkçe'},
    ta: {name: 'Tamil', native: 'தமிழ்'},
    vi: {name: 'Vietnamese', native: 'Tiếng Việt'},
    ko: {name: 'Korean', native: '한국어'},
    it: {name: 'Italian', native: 'Italiano'},
    fa: {name: 'Persian', native: 'فارسی'},
    th: {name: 'Thai', native: 'ไทย'},
    sw: {name: 'Swahili', native: 'Kiswahili'}
  };
  const DICTIONARY_WORD_RE = /^[\p{L}\p{M}'’\-\u200c\u200d]+$/u;
  const DICTIONARY_LETTER_RE = /\p{L}/u;
  const DICTIONARY_PATTERNS = [
    /^(?:define|definition of|meaning of)\s+(.+?)[?.!。？！]*$/i,
    /^what (?:does|do) (.+?) mean[?.!。？！]*$/i,
    /^what(?:'s| is) the (?:definition|meaning) of (.+?)[?.!。？！]*$/i
  ];
  const IDIOM_DEFINITIONS = {
    'raining cats and dogs': {
      word: 'raining cats and dogs', phonetic: '',
      text: 'raining cats and dogs (idiom): raining very heavily.',
      meanings: [{part_of_speech: 'idiom', definitions: [{definition: 'Raining very heavily.'}], synonyms: [], antonyms: []}],
      synonyms: [], antonyms: [], language: {code: 'en', name: 'English', native: 'English'}, note: 'Idiom. Bengali: মুষলধারে.'
    },
    'break a leg': {
      word: 'break a leg', phonetic: '',
      text: 'break a leg (idiom): good luck, often said to performers before a show.',
      meanings: [{part_of_speech: 'idiom', definitions: [{definition: 'Good luck, often said to performers before a show.'}], synonyms: [], antonyms: []}],
      synonyms: [], antonyms: [], language: {code: 'en', name: 'English', native: 'English'}, note: 'Idiom. Bengali: শুভকামনা.'
    },
    'piece of cake': {
      word: 'piece of cake', phonetic: '',
      text: 'piece of cake (idiom): something very easy to do.',
      meanings: [{part_of_speech: 'idiom', definitions: [{definition: 'Something very easy to do.'}], synonyms: [], antonyms: []}],
      synonyms: [], antonyms: [], language: {code: 'en', name: 'English', native: 'English'}, note: 'Idiom. Bengali: খুব সহজ.'
    },
    'bite the bullet': {
      word: 'bite the bullet', phonetic: '',
      text: 'bite the bullet (idiom): to face a difficult situation with courage.',
      meanings: [{part_of_speech: 'idiom', definitions: [{definition: 'To face a difficult situation with courage.'}], synonyms: [], antonyms: []}],
      synonyms: [], antonyms: [], language: {code: 'en', name: 'English', native: 'English'}, note: 'Idiom. Bengali: সাহস করে মোকাবিলা করা.'
    },
    'spill the beans': {
      word: 'spill the beans', phonetic: '',
      text: 'spill the beans (idiom): to reveal a secret.',
      meanings: [{part_of_speech: 'idiom', definitions: [{definition: 'To reveal a secret.'}], synonyms: [], antonyms: []}],
      synonyms: [], antonyms: [], language: {code: 'en', name: 'English', native: 'English'}, note: 'Idiom. Bengali: গোপন কথা ফাঁস করা.'
    },
    'under the weather': {
      word: 'under the weather', phonetic: '',
      text: 'under the weather (idiom): feeling ill or unwell.',
      meanings: [{part_of_speech: 'idiom', definitions: [{definition: 'Feeling ill or unwell.'}], synonyms: [], antonyms: []}],
      synonyms: [], antonyms: [], language: {code: 'en', name: 'English', native: 'English'}, note: 'Idiom. Bengali: অসুস্থ.'
    },
    'cost an arm and a leg': {
      word: 'cost an arm and a leg', phonetic: '',
      text: 'cost an arm and a leg (idiom): to be very expensive.',
      meanings: [{part_of_speech: 'idiom', definitions: [{definition: 'To be very expensive.'}], synonyms: [], antonyms: []}],
      synonyms: [], antonyms: [], language: {code: 'en', name: 'English', native: 'English'}, note: 'Idiom. Bengali: খুব ব্যয়বহুল.'
    },
    'let the cat out of the bag': {
      word: 'let the cat out of the bag', phonetic: '',
      text: 'let the cat out of the bag (idiom): to reveal a secret.',
      meanings: [{part_of_speech: 'idiom', definitions: [{definition: 'To reveal a secret.'}], synonyms: [], antonyms: []}],
      synonyms: [], antonyms: [], language: {code: 'en', name: 'English', native: 'English'}, note: 'Idiom. Bengali: গোপন কথা ফাঁস করা.'
    },
    'hit the sack': {
      word: 'hit the sack', phonetic: '',
      text: 'hit the sack (idiom): to go to bed.',
      meanings: [{part_of_speech: 'idiom', definitions: [{definition: 'To go to bed.'}], synonyms: [], antonyms: []}],
      synonyms: [], antonyms: [], language: {code: 'en', name: 'English', native: 'English'}, note: 'Idiom. Bengali: ঘুমাতে যাওয়া.'
    },
    'a blessing in disguise': {
      word: 'a blessing in disguise', phonetic: '',
      text: 'a blessing in disguise (idiom): something good that seemed bad at first.',
      meanings: [{part_of_speech: 'idiom', definitions: [{definition: 'Something good that seemed bad at first.'}], synonyms: [], antonyms: []}],
      synonyms: [], antonyms: [], language: {code: 'en', name: 'English', native: 'English'}, note: 'Idiom.'
    },
    'actions speak louder than words': {
      word: 'actions speak louder than words', phonetic: '',
      text: 'actions speak louder than words (idiom): what you do matters more than what you say.',
      meanings: [{part_of_speech: 'idiom', definitions: [{definition: 'What you do matters more than what you say.'}], synonyms: [], antonyms: []}],
      synonyms: [], antonyms: [], language: {code: 'en', name: 'English', native: 'English'}, note: 'Idiom.'
    },
    'add insult to injury': {
      word: 'add insult to injury', phonetic: '',
      text: 'add insult to injury (idiom): to make a bad situation worse.',
      meanings: [{part_of_speech: 'idiom', definitions: [{definition: 'To make a bad situation worse.'}], synonyms: [], antonyms: []}],
      synonyms: [], antonyms: [], language: {code: 'en', name: 'English', native: 'English'}, note: 'Idiom.'
    },
    'back to the drawing board': {
      word: 'back to the drawing board', phonetic: '',
      text: 'back to the drawing board (idiom): start over.',
      meanings: [{part_of_speech: 'idiom', definitions: [{definition: 'Start over.'}], synonyms: [], antonyms: []}],
      synonyms: [], antonyms: [], language: {code: 'en', name: 'English', native: 'English'}, note: 'Idiom.'
    },
    'beat around the bush': {
      word: 'beat around the bush', phonetic: '',
      text: 'beat around the bush (idiom): avoid the main topic.',
      meanings: [{part_of_speech: 'idiom', definitions: [{definition: 'Avoid the main topic.'}], synonyms: [], antonyms: []}],
      synonyms: [], antonyms: [], language: {code: 'en', name: 'English', native: 'English'}, note: 'Idiom.'
    },
    'best of both worlds': {
      word: 'best of both worlds', phonetic: '',
      text: 'best of both worlds (idiom): enjoy the advantages of two things.',
      meanings: [{part_of_speech: 'idiom', definitions: [{definition: 'Enjoy the advantages of two things.'}], synonyms: [], antonyms: []}],
      synonyms: [], antonyms: [], language: {code: 'en', name: 'English', native: 'English'}, note: 'Idiom.'
    },
    'bite off more than you can chew': {
      word: 'bite off more than you can chew', phonetic: '',
      text: 'bite off more than you can chew (idiom): take on too much.',
      meanings: [{part_of_speech: 'idiom', definitions: [{definition: 'Take on too much.'}], synonyms: [], antonyms: []}],
      synonyms: [], antonyms: [], language: {code: 'en', name: 'English', native: 'English'}, note: 'Idiom.'
    },
    'burn the midnight oil': {
      word: 'burn the midnight oil', phonetic: '',
      text: 'burn the midnight oil (idiom): work late into the night.',
      meanings: [{part_of_speech: 'idiom', definitions: [{definition: 'Work late into the night.'}], synonyms: [], antonyms: []}],
      synonyms: [], antonyms: [], language: {code: 'en', name: 'English', native: 'English'}, note: 'Idiom.'
    },
    'call it a day': {
      word: 'call it a day', phonetic: '',
      text: 'call it a day (idiom): stop working.',
      meanings: [{part_of_speech: 'idiom', definitions: [{definition: 'Stop working.'}], synonyms: [], antonyms: []}],
      synonyms: [], antonyms: [], language: {code: 'en', name: 'English', native: 'English'}, note: 'Idiom.'
    },
    'cut corners': {
      word: 'cut corners', phonetic: '',
      text: 'cut corners (idiom): do something poorly to save time or money.',
      meanings: [{part_of_speech: 'idiom', definitions: [{definition: 'Do something poorly to save time or money.'}], synonyms: [], antonyms: []}],
      synonyms: [], antonyms: [], language: {code: 'en', name: 'English', native: 'English'}, note: 'Idiom.'
    },
    'get out of hand': {
      word: 'get out of hand', phonetic: '',
      text: 'get out of hand (idiom): become uncontrollable.',
      meanings: [{part_of_speech: 'idiom', definitions: [{definition: 'Become uncontrollable.'}], synonyms: [], antonyms: []}],
      synonyms: [], antonyms: [], language: {code: 'en', name: 'English', native: 'English'}, note: 'Idiom.'
    },
    'hang in there': {
      word: 'hang in there', phonetic: '',
      text: 'hang in there (idiom): do not give up.',
      meanings: [{part_of_speech: 'idiom', definitions: [{definition: 'Do not give up.'}], synonyms: [], antonyms: []}],
      synonyms: [], antonyms: [], language: {code: 'en', name: 'English', native: 'English'}, note: 'Idiom.'
    },
    'in hot water': {
      word: 'in hot water', phonetic: '',
      text: 'in hot water (idiom): in trouble.',
      meanings: [{part_of_speech: 'idiom', definitions: [{definition: 'In trouble.'}], synonyms: [], antonyms: []}],
      synonyms: [], antonyms: [], language: {code: 'en', name: 'English', native: 'English'}, note: 'Idiom.'
    },
    'kill two birds with one stone': {
      word: 'kill two birds with one stone', phonetic: '',
      text: 'kill two birds with one stone (idiom): solve two problems at once.',
      meanings: [{part_of_speech: 'idiom', definitions: [{definition: 'Solve two problems at once.'}], synonyms: [], antonyms: []}],
      synonyms: [], antonyms: [], language: {code: 'en', name: 'English', native: 'English'}, note: 'Idiom.'
    },
    'miss the boat': {
      word: 'miss the boat', phonetic: '',
      text: 'miss the boat (idiom): miss an opportunity.',
      meanings: [{part_of_speech: 'idiom', definitions: [{definition: 'Miss an opportunity.'}], synonyms: [], antonyms: []}],
      synonyms: [], antonyms: [], language: {code: 'en', name: 'English', native: 'English'}, note: 'Idiom.'
    },
    'on the same page': {
      word: 'on the same page', phonetic: '',
      text: 'on the same page (idiom): agree.',
      meanings: [{part_of_speech: 'idiom', definitions: [{definition: 'Agree.'}], synonyms: [], antonyms: []}],
      synonyms: [], antonyms: [], language: {code: 'en', name: 'English', native: 'English'}, note: 'Idiom.'
    },
    'pull someone\'s leg': {
      word: 'pull someone\'s leg', phonetic: '',
      text: 'pull someone\'s leg (idiom): joke with someone.',
      meanings: [{part_of_speech: 'idiom', definitions: [{definition: 'Joke with someone.'}], synonyms: [], antonyms: []}],
      synonyms: [], antonyms: [], language: {code: 'en', name: 'English', native: 'English'}, note: 'Idiom.'
    },
    'see eye to eye': {
      word: 'see eye to eye', phonetic: '',
      text: 'see eye to eye (idiom): agree completely.',
      meanings: [{part_of_speech: 'idiom', definitions: [{definition: 'Agree completely.'}], synonyms: [], antonyms: []}],
      synonyms: [], antonyms: [], language: {code: 'en', name: 'English', native: 'English'}, note: 'Idiom.'
    },
    'take it easy': {
      word: 'take it easy', phonetic: '',
      text: 'take it easy (idiom): relax.',
      meanings: [{part_of_speech: 'idiom', definitions: [{definition: 'Relax.'}], synonyms: [], antonyms: []}],
      synonyms: [], antonyms: [], language: {code: 'en', name: 'English', native: 'English'}, note: 'Idiom. Bengali: আরাম করা.'
    },
    'the early bird catches the worm': {
      word: 'the early bird catches the worm', phonetic: '',
      text: 'the early bird catches the worm (idiom): starting early brings success.',
      meanings: [{part_of_speech: 'idiom', definitions: [{definition: 'Starting early brings success.'}], synonyms: [], antonyms: []}],
      synonyms: [], antonyms: [], language: {code: 'en', name: 'English', native: 'English'}, note: 'Idiom.'
    },
    'once in a blue moon': {
      word: 'once in a blue moon', phonetic: '',
      text: 'once in a blue moon (idiom): very rarely.',
      meanings: [{part_of_speech: 'idiom', definitions: [{definition: 'Very rarely.'}], synonyms: [], antonyms: []}],
      synonyms: [], antonyms: [], language: {code: 'en', name: 'English', native: 'English'}, note: 'Idiom. Bengali: খুব কমই.'
    },
    'when pigs fly': {
      word: 'when pigs fly', phonetic: '',
      text: 'when pigs fly (idiom): never.',
      meanings: [{part_of_speech: 'idiom', definitions: [{definition: 'Never.'}], synonyms: [], antonyms: []}],
      synonyms: [], antonyms: [], language: {code: 'en', name: 'English', native: 'English'}, note: 'Idiom.'
    },
    'cats and dogs': {
      word: 'cats and dogs', phonetic: '',
      text: 'cats and dogs (idiom): raining very heavily.',
      meanings: [{part_of_speech: 'idiom', definitions: [{definition: 'Raining very heavily.'}], synonyms: [], antonyms: []}],
      synonyms: [], antonyms: [], language: {code: 'en', name: 'English', native: 'English'}, note: 'Idiom. Bengali: মুষলধারে.'
    }
  };
  const DICTIONARY_SCRIPT_TESTS = [
    [/[\u0980-\u09FF]/, 'bn'],
    [/[\u0900-\u097F]/, 'hi'],
    [/[\u0B80-\u0BFF]/, 'ta'],
    [/[\u0C00-\u0C7F]/, 'te'],
    [/[\u0E00-\u0E7F]/, 'th'],
    [/[\u3040-\u309F\u30A0-\u30FF\u31F0-\u31FF]/, 'ja'],
    [/[\uAC00-\uD7AF\u1100-\u11FF\u3130-\u318F]/, 'ko'],
    [/[\u0400-\u04FF]/, 'ru'],
    [/[\u4E00-\u9FFF\u3400-\u4DBF]/, 'zh']
  ];

  const cleanText = (value, limit = 700) => String(value || '')
    .replace(/<[^>]*>/g, ' ')
    .replace(/&nbsp;/gi, ' ')
    .replace(/&amp;/gi, '&')
    .replace(/&quot;/gi, '"')
    .replace(/&#39;|&apos;/gi, "'")
    .replace(/&lt;/gi, '<')
    .replace(/&gt;/gi, '>')
    .replace(/\s+/g, ' ')
    .trim()
    .slice(0, limit);

  const domainFromUrl = raw => {
    const match = String(raw || '').match(/^https?:\/\/([^\/?#]+)/i);
    if (!match) return '';
    return match[1].replace(/:.*$/, '').replace(/^www\./i, '').toLowerCase();
  };

  const liveDoc = (url, title, description, published, provider) => {
    const raw = String(url || '').trim();
    if (!/^https?:\/\//i.test(raw)) return null;
    const href = raw.split('#')[0];
    if (!href) return null;
    if (!/^https?:/i.test(href)) return null;
    return {
      url: href,
      domain: domainFromUrl(href),
      title: cleanText(title, 300) || domainFromUrl(href) || 'Source',
      description: cleanText(description, 700),
      published: published || '',
      fetched_at: new Date().toISOString().slice(0, 19) + '+00:00',
      provider
    };
  };


  /* ---------- Prism: our own index, Porter stemmer and query engine ---------- */

  const PRISM_TITLE_WEIGHT = 3.0;
  const PRISM_K1 = 1.2;
  const PRISM_B = 0.75;
  const PRISM_AUTHORITY_WEIGHT = 0.001;
  const PRISM_PHONETIC_WEIGHT = 0.45;

  /* ---------- Bangla (বাংলা) and Banglish search helpers ---------- */
  const BANGLA_CHAR_RE = /[\u0980-\u09FF]/;
  const BANGLA_ANY_RE = /[\u0980-\u09FF\u200b\u200c\u200d\ufeff]/;
  const BANGLA_STOP_WORDS = new Set(['ও', 'এবং', 'কিন্তু', 'এর', 'থেকে', 'জন্য', 'একটি', 'একটা', 'এই', 'সেই', 'কি', 'কী', 'কে', 'কেন', 'কখন', 'কোথায়', 'কীভাবে', 'কত', 'আমি', 'আমার', 'আমরা', 'তুমি', 'তোমার', 'আপনি', 'আপনার', 'সে', 'তারা', 'তা', 'তে', 'এ', 'বা', 'কিংবা', 'অথবা', 'না', 'নেই', 'নয়', 'হয়', 'হয়েছে', 'ছিল', 'আছে', 'সব', 'প্রতি', 'মধ্যে', 'উপর', 'নিচে', 'সাথে', 'দিয়ে', 'করে', 'হতে', 'থাকে', 'যে', 'যা', 'যার', 'যদি', 'তাহলে', 'তবে', 'মতো', 'অনেক', 'খুব', 'আর', 'ই', 'তো']);
  const BANGLA_CONSONANTS = {
    'ক': 'k', 'খ': 'kh', 'গ': 'g', 'ঘ': 'gh', 'ঙ': 'ng',
    'চ': 'ch', 'ছ': 'chh', 'জ': 'j', 'ঝ': 'jh', 'ঞ': 'n',
    'ট': 't', 'ঠ': 'th', 'ড': 'd', 'ঢ': 'dh', 'ণ': 'n',
    'ত': 't', 'থ': 'th', 'দ': 'd', 'ধ': 'dh', 'ন': 'n',
    'প': 'p', 'ফ': 'ph', 'ব': 'b', 'ভ': 'bh', 'ম': 'm',
    'য': 'j', 'র': 'r', 'ল': 'l', 'শ': 'sh', 'ষ': 'sh', 'স': 's', 'হ': 'h',
    'ৎ': 't', 'ং': 'ng', 'ঃ': 'h', 'ঁ': ''
  };
  const BANGLA_INHERENT = new Set(Object.keys(BANGLA_CONSONANTS).filter(ch => !'ংঃঁৎ'.includes(ch)));
  const BANGLA_INDEPENDENT = {
    'অ': 'o', 'আ': 'a', 'ই': 'i', 'ঈ': 'i', 'উ': 'u', 'ঊ': 'u', 'ঋ': 'ri',
    'এ': 'e', 'ঐ': 'oi', 'ও': 'o', 'ঔ': 'ou'
  };
  const BANGLA_VOWEL_SIGNS = {
    'া': 'a', 'ি': 'i', 'ী': 'i', 'ু': 'u', 'ূ': 'u', 'ৃ': 'ri',
    'ে': 'e', 'ৈ': 'oi', 'ো': 'o', 'ৌ': 'ou'
  };
  const BANGLA_DIGITS = {'০': '0', '১': '1', '২': '2', '৩': '3', '৪': '4', '৫': '5', '৬': '6', '৭': '7', '৮': '8', '৯': '9'};
  const BANGLA_CONJUNCTS = {
    'কষ': 'kkh', 'জঞ': 'gy', 'ঞ্চ': 'nc', 'ঞ্জ': 'nj',
    'নত': 'nt', 'নধ': 'ndh', 'নন': 'nn',
    'মপ': 'mp', 'মব': 'mb', 'মম': 'mm',
    'সত': 'st', 'সথ': 'sth', 'তর': 'tr', 'পর': 'pr', 'বর': 'br',
    'কর': 'kr', 'গর': 'gr', 'দর': 'dr', 'ভর': 'bhr', 'শর': 'shr', 'সর': 'sr',
    'হম': 'hm', 'হন': 'hn', 'টর': 'tr', 'ডর': 'dr', 'ফর': 'phr'
  };
  const BANGLA_NUKTA_LETTERS = {'য': 'y', 'ড': 'r', 'ঢ': 'rh'};
  const BANGLA_PHONETIC_RULES = [['chh', 'c'], ['bh', 'v'], ['ph', 'f'], ['sh', 's'], ['oo', 'u'], ['ou', 'u'], ['ee', 'i'], ['ei', 'i'], ['aa', 'a']];

  function normalizeBangla(text) {
    let value = String(text || '');
    if (value.normalize) value = value.normalize('NFC');
    value = value.split('\u09df').join('\u09af\u09bc').split('\u09dc').join('\u09a1\u09bc').split('\u09dd').join('\u09a2\u09bc');
    return value.replace(/[\u200b\u200c\u200d\ufeff]/g, '').replace(/[\u0964\u0965\u09f3]/g, ' ');
  }

  function transliterateBangla(text) {
    const chars = Array.from(normalizeBangla(text));
    const out = [];
    let index = 0;
    while (index < chars.length) {
      const char = chars[index];
      const next = chars[index + 1];
      if (index + 2 < chars.length && chars[index + 1] === '\u09cd') {
        const pair = BANGLA_CONJUNCTS[char + chars[index + 2]];
        if (pair !== undefined) { out.push(pair); index += 3; continue; }
      }
      if (next === '\u09bc' && BANGLA_NUKTA_LETTERS[char] !== undefined) {
        out.push(BANGLA_NUKTA_LETTERS[char]); index += 2; continue;
      }
      if (char === '\u09cd') { index += 1; continue; }
      if (BANGLA_VOWEL_SIGNS[char] !== undefined) {
        out.push(BANGLA_VOWEL_SIGNS[char]);
      } else if (BANGLA_INDEPENDENT[char] !== undefined) {
        out.push(BANGLA_INDEPENDENT[char]);
      } else if (BANGLA_CONSONANTS[char] !== undefined) {
        out.push(BANGLA_CONSONANTS[char]);
        if (BANGLA_INHERENT.has(char) && index + 1 < chars.length) {
          const following = chars[index + 1];
          if (BANGLA_INHERENT.has(following) || BANGLA_INDEPENDENT[following] !== undefined) out.push('o');
        }
      } else if (BANGLA_DIGITS[char] !== undefined) {
        out.push(BANGLA_DIGITS[char]);
      } else if (!BANGLA_CHAR_RE.test(char)) {
        out.push(char);
      }
      index += 1;
    }
    return out.join('');
  }

  function banglishPhonetic(token) {
    let value = String(token || '').toLowerCase();
    for (const [old, replacement] of BANGLA_PHONETIC_RULES) value = value.split(old).join(replacement);
    return value.replace(/(.)\1+/g, '$1');
  }

  function prismIsStopWord(token) { return STOP_WORDS.has(token) || BANGLA_STOP_WORDS.has(token); }

  const prismWords = text => {
    let value = String(text || '');
    if (BANGLA_ANY_RE.test(value)) value = normalizeBangla(value);
    return value.toLowerCase().match(/[\p{L}\p{N}\u0980-\u09FF]+(?:\+\+|#)?/gu) || [];
  };

  class PorterStemmer {
    constructor() { this.b = ''; this.k = 0; this.j = 0; }
    cons(i) {
      const ch = this.b[i];
      if ('aeiou'.includes(ch)) return false;
      if (ch === 'y') return i === 0 ? true : !this.cons(i - 1);
      return true;
    }
    m() {
      let n = 0;
      let i = 0;
      while (true) {
        if (i > this.j) return n;
        if (!this.cons(i)) break;
        i++;
      }
      i++;
      while (true) {
        while (true) {
          if (i > this.j) return n;
          if (this.cons(i)) break;
          i++;
        }
        i++;
        n++;
        while (true) {
          if (i > this.j) return n;
          if (!this.cons(i)) break;
          i++;
        }
        i++;
      }
    }
    vowelInStem() {
      for (let i = 0; i <= this.j; i++) if (!this.cons(i)) return true;
      return false;
    }
    doublec(j) {
      if (j < 1 || this.b[j] !== this.b[j - 1]) return false;
      return this.cons(j);
    }
    cvc(i) {
      if (i < 2 || !this.cons(i) || this.cons(i - 1) || !this.cons(i - 2)) return false;
      return !'wxy'.includes(this.b[i]);
    }
    ends(s) {
      const length = s.length;
      if (length > this.k + 1 || s[s.length - 1] !== this.b[this.k]) return false;
      if (this.b.slice(this.k - length + 1, this.k + 1) !== s) return false;
      this.j = this.k - length;
      return true;
    }
    setto(s) {
      this.b = this.b.slice(0, this.j + 1) + s + this.b.slice(this.k + 1);
      this.k = this.j + s.length;
    }
    r(s) { if (this.m() > 0) this.setto(s); }
    step1ab() {
      if (this.b[this.k] === 's') {
        if (this.ends('sses')) this.k -= 2;
        else if (this.ends('ies')) this.setto('i');
        else if (this.b[this.k - 1] !== 's') this.k -= 1;
      }
      if (this.ends('eed')) { if (this.m() > 0) this.k -= 1; }
      else if ((this.ends('ed') || this.ends('ing')) && this.vowelInStem()) {
        this.k = this.j;
        if (this.ends('at')) this.setto('ate');
        else if (this.ends('bl')) this.setto('ble');
        else if (this.ends('iz')) this.setto('ize');
        else if (this.doublec(this.k)) {
          this.k -= 1;
          if ('lsz'.includes(this.b[this.k])) this.k += 1;
        } else if (this.m() === 1 && this.cvc(this.k)) this.setto('e');
      }
    }
    step1c() {
      if (this.ends('y') && this.vowelInStem()) {
        this.b = this.b.slice(0, this.k) + 'i' + this.b.slice(this.k + 1);
      }
    }
    step2() {
      if (this.k < 1) return;
      const ch = this.b[this.k - 1];
      if (ch === 'a') {
        if (this.ends('ational')) this.r('ate');
        else if (this.ends('tional')) this.r('tion');
      } else if (ch === 'c') {
        if (this.ends('enci')) this.r('ence');
        else if (this.ends('anci')) this.r('ance');
      } else if (ch === 'e') {
        if (this.ends('izer')) this.r('ize');
      } else if (ch === 'l') {
        if (this.ends('bli')) this.r('ble');
        else if (this.ends('alli')) this.r('al');
        else if (this.ends('entli')) this.r('ent');
        else if (this.ends('eli')) this.r('e');
        else if (this.ends('ousli')) this.r('ous');
      } else if (ch === 'o') {
        if (this.ends('ization')) this.r('ize');
        else if (this.ends('ation')) this.r('ate');
        else if (this.ends('ator')) this.r('ate');
      } else if (ch === 's') {
        if (this.ends('alism')) this.r('al');
        else if (this.ends('iveness')) this.r('ive');
        else if (this.ends('fulness')) this.r('ful');
        else if (this.ends('ousness')) this.r('ous');
      } else if (ch === 't') {
        if (this.ends('aliti')) this.r('al');
        else if (this.ends('iviti')) this.r('ive');
        else if (this.ends('biliti')) this.r('ble');
      } else if (ch === 'g') {
        if (this.ends('logi')) this.r('log');
      }
    }
    step3() {
      const ch = this.b[this.k];
      if (ch === 'e') {
        if (this.ends('icate')) this.r('ic');
        else if (this.ends('ative')) this.r('');
        else if (this.ends('alize')) this.r('al');
      } else if (ch === 'i') {
        if (this.ends('iciti')) this.r('ic');
      } else if (ch === 'l') {
        if (this.ends('ical')) this.r('ic');
        else if (this.ends('ful')) this.r('');
      } else if (ch === 's') {
        if (this.ends('ness')) this.r('');
      }
    }
    step4() {
      if (this.k < 1) return;
      const ch = this.b[this.k - 1];
      if (ch === 'a') {
        if (!this.ends('al')) return;
      } else if (ch === 'c') {
        if (!(this.ends('ance') || this.ends('ence'))) return;
      } else if (ch === 'e') {
        if (!this.ends('er')) return;
      } else if (ch === 'i') {
        if (!this.ends('ic')) return;
      } else if (ch === 'l') {
        if (!(this.ends('able') || this.ends('ible'))) return;
      } else if (ch === 'n') {
        if (this.ends('ant') || this.ends('ement') || this.ends('ment') || this.ends('ent')) { /* ok */ }
        else if (this.ends('ion') && this.j >= 0 && 'st'.includes(this.b[this.j])) { /* ok */ }
        else return;
      } else if (ch === 'o') {
        if (this.ends('ion') && this.j >= 0 && 'st'.includes(this.b[this.j])) { /* ok */ }
        else if (!this.ends('ou')) return;
      } else if (ch === 's') {
        if (!this.ends('ism')) return;
      } else if (ch === 't') {
        if (!(this.ends('ate') || this.ends('iti'))) return;
      } else if (ch === 'u') {
        if (!this.ends('ous')) return;
      } else if (ch === 'v') {
        if (!this.ends('ive')) return;
      } else if (ch === 'z') {
        if (!this.ends('ize')) return;
      } else return;
      if (this.m() > 1) this.k = this.j;
    }
    step5() {
      this.j = this.k;
      if (this.b[this.k] === 'e') {
        const a = this.m();
        if (a > 1 || (a === 1 && !this.cvc(this.k - 1))) this.k -= 1;
      }
      if (this.k > 0 && this.b[this.k] === 'l' && this.doublec(this.k) && this.m() > 1) this.k -= 1;
    }
    stem(word) {
      const lower = String(word || '').toLowerCase();
      if (lower.length <= 3) return lower;
      this.b = lower;
      this.k = lower.length - 1;
      this.j = 0;
      this.step1ab();
      this.step1c();
      this.step2();
      this.step3();
      this.step4();
      this.step5();
      return this.b.slice(0, this.k + 1);
    }
  }

  const porterStemmer = new PorterStemmer();
  const porterCache = new Map();
  function porterStem(word) {
    const lower = String(word || '').toLowerCase();
    let cached = porterCache.get(lower);
    if (cached === undefined) {
      cached = porterStemmer.stem(lower);
      if (porterCache.size < 50000) porterCache.set(lower, cached);
    }
    return cached;
  }

  function prismTokenKeys(token) {
    const raw = String(token || '').toLowerCase();
    if (BANGLA_CHAR_RE.test(raw)) {
      const primary = normalizeBangla(raw).toLowerCase();
      const phonetic = banglishPhonetic(transliterateBangla(primary));
      return phonetic && phonetic !== primary ? [primary, phonetic] : [primary];
    }
    const primary = porterStem(raw);
    if (!/^[a-z]+$/.test(raw)) return [primary];
    const phonetic = banglishPhonetic(raw);
    return phonetic && phonetic !== primary ? [primary, phonetic] : [primary];
  }

  const prismExpandedKeys = text => prismWords(text).flatMap(prismTokenKeys);
  const prismTokenize = text => prismWords(text).filter(raw => !prismIsStopWord(raw)).flatMap(prismTokenKeys);

  let prismIndexPromise = null;

  async function loadPrismIndex() {
    if (prismIndexPromise) return prismIndexPromise;
    prismIndexPromise = (async () => {
      try {
        const response = await fetch('prism-index.json?v=5', {headers: {'Accept': 'application/json'}});
        if (!response.ok) throw new Error('Prism index file not found.');
        const index = await response.json();
        return index;
      } catch (error) {
        prismIndexPromise = null;
        throw error;
      }
    })();
    return prismIndexPromise;
  }

  function prismEditDistance(left, right, limit) {
    // Only cells within limit steps of the diagonal are checked. Stop when a whole row is above the limit.
    if (Math.abs(left.length - right.length) > limit) return limit + 1;
    if (left === right) return 0;
    const width = right.length;
    const big = limit + 1;
    let previous = Array.from({length: width + 1}, (_, index) => index <= limit ? index : big);
    for (let i = 1; i <= left.length; i++) {
      const current = new Array(width + 1).fill(big);
      current[0] = i <= limit ? i : big;
      const start = Math.max(1, i - limit);
      const end = Math.min(width, i + limit);
      let rowMin = current[0];
      for (let j = start; j <= end; j++) {
        const value = Math.min(big, previous[j] + 1, current[j - 1] + 1,
          previous[j - 1] + (left[i - 1] === right[j - 1] ? 0 : 1));
        current[j] = value;
        if (value < rowMin) rowMin = value;
      }
      if (rowMin > limit) return big;
      previous = current;
    }
    return previous[width];
  }

  function prismResolveTerm(postings, term) {
    return has(postings, term) ? [term] : [];
  }

  function prismParseQuery(rawQuery) {
    const raw = String(rawQuery || '').trim();
    const phrases = [];
    const phrasePattern = /"([^"]+)"/g;
    let match;
    while ((match = phrasePattern.exec(raw))) {
      const phrase = match[1].trim().toLowerCase();
      if (phrase) phrases.push(phrase);
    }
    const rest = raw.replace(/"[^"]*"/g, ' ');
    const sites = [];
    const after = [];
    const before = [];
    const tokens = [];
    const pairs = [];
    const variants = new Map();
    for (const piece of rest.split(/\s+/)) {
      if (!piece) continue;
      const low = piece.toLowerCase();
      if (low.startsWith('site:') && low.length > 5) {
        const site = low.slice(5).replace(/^[.,/]+|[.,/]+$/g, '').replace(/^www\./, '');
        if (site && !sites.includes(site)) sites.push(site);
        continue;
      }
      if (low.startsWith('after:') || low.startsWith('before:')) {
        const value = low.slice(low.indexOf(':') + 1).replace(/^[.,/]+|[.,/]+$/g, '');
        if (/^\d{4}-\d{2}-\d{2}$/.test(value)) {
          const target = low.startsWith('after:') ? after : before;
          if (!target.includes(value)) target.push(value);
        }
        continue;
      }
      let cleaned = piece.replace(/^[()[\]{},]+|[()[\]{},]+$/g, '');
      if (!cleaned) continue;
      if (['AND', 'OR', 'NOT'].includes(cleaned)) { tokens.push(cleaned); continue; }
      if (cleaned.startsWith('-') && cleaned.length > 1) { tokens.push('NOT'); cleaned = cleaned.slice(1); }
      for (const token of prismWords(cleaned)) {
        if (prismIsStopWord(token)) continue;
        const keys = prismTokenKeys(token);
        const primary = keys[0];
        tokens.push(primary);
        if (!pairs.some(item => item[1] === primary)) pairs.push([token, primary]);
        if (!variants.has(primary)) variants.set(primary, [primary]);
        for (const key of keys) if (!variants.get(primary).includes(key)) variants.get(primary).push(key);
      }
    }
    const groups = [[]];
    const negated = [];
    let negateNext = false;
    for (const token of tokens) {
      if (token === 'OR') {
        if (groups[groups.length - 1].length) groups.push([]);
        continue;
      }
      if (token === 'AND') continue;
      if (token === 'NOT') { negateNext = true; continue; }
      if (negateNext) { negated.push(token); negateNext = false; }
      else if (!groups[groups.length - 1].includes(token)) groups[groups.length - 1].push(token);
    }
    const cleanGroups = groups.filter(group => group.length);
    const terms = [];
    for (const group of cleanGroups) for (const token of group) if (!terms.includes(token)) terms.push(token);
    return {query: raw, phrases, sites, after, before, groups: cleanGroups, terms, negated, pairs, variants};
  }

  const prismStemSet = text => new Set(prismExpandedKeys(text));
  function prismFieldKeys(list) {
    const primaryList = [];
    const primarySet = new Set();
    const allSet = new Set();
    for (const word of list) {
      const keys = prismTokenKeys(word);
      primaryList.push(keys[0]);
      primarySet.add(keys[0]);
      for (const key of keys) allSet.add(key);
    }
    return {primaryList, primarySet, allSet};
  }
  function prismContainsSequence(tokens, needle) {
    if (!needle.length) return true;
    if (needle.length > tokens.length) return false;
    for (let index = 0; index <= tokens.length - needle.length; index++) {
      let match = true;
      for (let offset = 0; offset < needle.length; offset++) {
        if (tokens[index + offset] !== needle[offset]) { match = false; break; }
      }
      if (match) return true;
    }
    return false;
  }
  function prismDocHasPhrase(doc, phrase) {
    const needle = prismWords(phrase);
    if (!needle.length) return true;
    const fields = [doc.title, doc.headings, doc.url, doc.description, doc.text];
    return fields.some(value => prismContainsSequence(prismWords(String(value || '')), needle));
  }

  function prismMakeSnippet(doc, parsed) {
    const terms = new Set(parsed.terms.concat(prismTokenize(parsed.phrases.join(' '))));
    const text = ((doc.description || '') + ' ' + (doc.text || '')).replace(/\s+/g, ' ').trim();
    if (!text) return '';
    const sentences = text.split(/(?<=[.!?])\s+/).map(item => item.trim()).filter(item => item.length >= 25);
    let best = '';
    let bestScore = -1;
    for (let index = 0; index < sentences.length && index < 12; index++) {
      const overlap = [...prismStemSet(sentences[index])].filter(term => terms.has(term)).length;
      const score = overlap - index * 0.05;
      if (score > bestScore) { best = sentences[index]; bestScore = score; }
    }
    if (!best || bestScore <= 0) best = text.slice(0, 240);
    let snippet = best;
    if (snippet.length > 260) {
      const lower = snippet.toLowerCase();
      let anchor = -1;
      for (const match of lower.matchAll(/[\p{L}\p{N}\u0980-\u09FF]+(?:\+\+|#)?/gu)) {
        if (prismTokenKeys(match[0]).some(key => terms.has(key))) { anchor = match.index; break; }
      }
      if (anchor > 140) {
        let start = lower.lastIndexOf(' ', Math.max(0, anchor - 110));
        start = start >= 0 ? start + 1 : Math.max(0, anchor - 110);
        const cut = snippet.slice(start, start + 255);
        const space = cut.lastIndexOf(' ');
        snippet = (start > 0 ? '…' : '') + cut.slice(0, space > 120 ? space : cut.length).replace(/[ ,;:]+$/, '') + '…';
      } else {
        const cut = snippet.slice(0, 255);
        const space = cut.lastIndexOf(' ');
        snippet = cut.slice(0, space > 120 ? space : 255).replace(/[ ,;:]+$/, '') + '…';
      }
    }
    return snippet;
  }

  function searchPrismIndex(index, query, limit, synonyms) {
    const docs = index.docs || [];
    const postings = index.postings || {};
    if (!docs.length) return [];
    const parsed = prismParseQuery(query);
    if (!parsed.terms.length && !parsed.phrases.length) return [];
    const lengths = index.lengths || docs.map(() => 1);
    const avgdl = lengths.reduce((sum, value) => sum + value, 0) / Math.max(lengths.length, 1);
    const totalDocs = docs.length;
    const variants = parsed.variants || new Map();
    const termKeys = new Map();
    for (const term of parsed.terms) {
      const keys = (variants.get(term) || [term]).filter(key => has(postings, key));
      if (keys.length) termKeys.set(term, keys);
    }
    if (!termKeys.size && !parsed.phrases.length) return [];
    let siteIds = null;
    if (parsed.sites.length) {
      siteIds = new Set();
      docs.forEach((doc, id) => {
        const domain = String(doc.domain || '').toLowerCase().replace(/^www\./, '');
        if (parsed.sites.some(site => domain === site || domain.endsWith('.' + site))) siteIds.add(id);
      });
    }
    let dateIds = null;
    if ((parsed.after || []).length || (parsed.before || []).length) {
      dateIds = new Set();
      const afterMin = (parsed.after || []).length ? [...parsed.after].sort().pop() : '';
      const beforeMax = (parsed.before || []).length ? [...parsed.before].sort()[0] : '';
      docs.forEach((doc, id) => {
        const when = String(doc.published || doc.fetched_at || '').slice(0, 10);
        if (!/^\d{4}-\d{2}-\d{2}$/.test(when)) return;
        if (afterMin && when < afterMin) return;
        if (beforeMax && when > beforeMax) return;
        dateIds.add(id);
      });
    }
    const excluded = new Set();
    for (const term of parsed.negated) {
      for (const key of variants.get(term) || [term]) {
        for (const entry of postings[key] || []) excluded.add(entry[0]);
      }
    }
    const scores = new Map();
    const matched = new Map();
    for (const [term, keys] of termKeys) {
      const primaryKey = (variants.get(term) || [term])[0];
      for (const key of keys) {
        const entries = postings[key] || [];
        const df = entries.length;
        if (!df) continue;
        const idf = Math.log(1 + (totalDocs - df + 0.5) / (df + 0.5));
        const weight = key === primaryKey ? 1 : PRISM_PHONETIC_WEIGHT;
        for (const entry of entries) {
          const docId = entry[0];
          const tf = entry[1] * PRISM_TITLE_WEIGHT + entry[2];
          if (tf <= 0) continue;
          const dl = docId < lengths.length ? lengths[docId] : avgdl;
          const denom = tf + PRISM_K1 * (1 - PRISM_B + PRISM_B * dl / Math.max(avgdl, 1));
          scores.set(docId, (scores.get(docId) || 0) + weight * idf * tf * (PRISM_K1 + 1) / denom);
          if (!matched.has(docId)) matched.set(docId, new Set());
          matched.get(docId).add(term);
        }
      }
    }
    const haystacks = new Map();
    const haystack = docId => {
      if (!haystacks.has(docId)) {
        const doc = docs[docId];
        haystacks.set(docId, ((doc.title || '') + ' ' + (doc.description || '') + ' ' + (doc.text || '')).toLowerCase());
      }
      return haystacks.get(docId);
    };
    const phraseLower = parsed.phrases.map(phrase => phrase.toLowerCase());
    const phraseTokens = phraseLower.map(phrase => prismWords(phrase));
    const passesFilters = docId => {
      if (excluded.has(docId)) return false;
      if (siteIds && !siteIds.has(docId)) return false;
      if (dateIds && !dateIds.has(docId)) return false;
      if (phraseLower.length) {
        const doc = docs[docId];
        if (!phraseLower.every(phrase => prismDocHasPhrase(doc, phrase))) return false;
      }
      return true;
    };
    const groups = parsed.groups;
    const queryStemmed = parsed.terms.join(' ');
    const multiTerm = parsed.terms.length > 1;
    const urlKey = value => String(value || '').trim().toLowerCase()
      .replace(/^https?:\/\/(?:www\.)?/, '').split('#')[0].split('?')[0].replace(/\/+$/, '');
    const rawQueryTrimmed = String(query || '').trim();
    const queryUrlKey = urlKey(rawQueryTrimmed);
    const queryIsUrl = /^(?:https?:\/\/)?[\w.-]+\.[a-z]{2,}(?:\/|$)/i.test(rawQueryTrimmed) && !/\s/.test(rawQueryTrimmed);
    const clickCounts = prismClickCounts(query);
    const rank = relaxed => {
      const ranked = [];
      const candidates = scores.size
        ? [...scores.entries()]
        : (phraseLower.length ? docs.map((_, id) => [id, 0]) : []);
      for (const [docId, base] of candidates) {
        if (!docs[docId] || !passesFilters(docId)) continue;
        const doc = docs[docId];
        const titleWords = prismWords(doc.title || '');
        const titleInfo = prismFieldKeys(titleWords);
        const stemmedTitle = titleInfo.primaryList.join(' ');
        const headingWords = prismWords(doc.headings || '');
        const headingInfo = prismFieldKeys(headingWords);
        const urlWords = prismWords(doc.url || '');
        const urlInfo = prismFieldKeys(urlWords);
        const bodyWords = prismWords((doc.description || '') + ' ' + (doc.text || ''));
        const bodyInfo = prismFieldKeys(bodyWords);
        const docKeySet = new Set([...titleInfo.allSet, ...headingInfo.allSet, ...urlInfo.allSet, ...bodyInfo.allSet]);
        const have = new Set(parsed.terms.filter(term => (variants.get(term) || [term]).some(key => docKeySet.has(key))));
        if (parsed.terms.length && !have.size) continue;
        if (groups.length) {
          if (!groups.some(group => group.every(term => have.has(term)))) continue;
        }
        const coverage = parsed.terms.length ? have.size / parsed.terms.length : 1;
        let score = base * (0.55 + 0.45 * coverage);
        const rawFields = [titleWords, headingWords, urlWords, bodyWords];
        for (let index = 0; index < phraseLower.length; index++) {
          const phraseWords = phraseTokens[index];
          if (prismContainsSequence(titleWords, phraseWords)) score += 3.0;
          else if (rawFields.some(field => prismContainsSequence(field, phraseWords))) score += 1.0;
        }
        if (multiTerm && stemmedTitle === queryStemmed) score += 3.0;
        if (queryIsUrl && urlKey(doc.url || '') === queryUrlKey) score += 5.0;
        for (const term of parsed.terms) {
          const primary = (variants.get(term) || [term])[0];
          if (titleInfo.primarySet.has(primary)) {
            score += 1.5;
            if (stemmedTitle === primary || stemmedTitle.startsWith(primary + ' ')) score += 1.0;
          }
          if (headingInfo.primarySet.has(primary)) score += 1.0;
          if (urlInfo.primarySet.has(primary)) score += 1.0;
        }
        const descriptionLower = String(doc.description || '').toLowerCase();
        const rawTerms = (parsed.pairs && parsed.pairs.length ? parsed.pairs.map(pair => String(pair[0]).toLowerCase()) : parsed.terms);
        for (const term of rawTerms) {
          if (new RegExp('^(?:the )?' + escapeRegExp(term) + ' (?:is|are|was|were|refers to)\\b').test(descriptionLower)) {
            score += 1.2;
            break;
          }
        }
        const authority = Number(doc.authority || 0);
        score += PRISM_AUTHORITY_WEIGHT * authority;
        const clicks = clickCounts.get(docId) || 0;
        if (clicks) score *= 1 + Math.min(0.25, 0.06 * Math.log1p(clicks));
        ranked.push([score, docId]);
      }
      return ranked;
    };
    let ranked = rank(false);
    ranked.sort((a, b) => b[0] - a[0] || a[1] - b[1]);
    return ranked.slice(0, limit).map(([score, docId]) => {
      const doc = {...docs[docId], provider: 'Prism', score: Math.round(score * 10000) / 10000, doc_id: docId};
      doc.snippet = prismMakeSnippet(doc, parsed);
      return doc;
    });
  }

  let prismVocabularyCache = null;

  function prismBuildTrie(counts) {
    const trie = new Map();
    for (const [word, count] of counts) {
      if (word.length < 2) continue;
      let node = trie;
      for (const ch of word) {
        let child = node.get(ch);
        if (!child) {
          child = new Map();
          node.set(ch, child);
        }
        node = child;
      }
      node.set('', [word, count]);
    }
    return trie;
  }

  function prismSpellingData(index) {
    if (prismVocabularyCache && prismVocabularyCache.index === index) return prismVocabularyCache;
    const counts = new Map();
    for (const doc of index.docs || []) {
      const text = ((doc.title || '') + ' ' + (doc.description || '') + ' ' + (doc.text || '')).toLowerCase();
      for (const word of prismWords(text)) {
        if (prismIsStopWord(word)) continue;
        counts.set(word, (counts.get(word) || 0) + 1);
      }
    }
    prismVocabularyCache = {index, counts, trie: prismBuildTrie(counts)};
    return prismVocabularyCache;
  }

  function prismEditDistance(left, right, limit) {
    if (Math.abs(left.length - right.length) > limit) return limit + 1;
    if (left === right) return 0;
    const len1 = left.length, len2 = right.length;
    let prev2 = Array.from({length: len2 + 1}, (_, i) => i);
    let prev1 = Array.from({length: len2 + 1}, (_, i) => i);
    for (let i = 1; i <= len1; i++) {
      const cur = [i].concat(new Array(len2).fill(0));
      for (let j = 1; j <= len2; j++) {
        const cost = left[i - 1] === right[j - 1] ? 0 : 1;
        cur[j] = Math.min(prev1[j] + 1, cur[j - 1] + 1, prev1[j - 1] + cost);
        if (i > 1 && j > 1 && left[i - 1] === right[j - 2] && left[i - 2] === right[j - 1]) {
          cur[j] = Math.min(cur[j], prev2[j - 2] + 1);
        }
      }
      if (Math.min(...cur) > limit) return limit + 1;
      prev2 = prev1;
      prev1 = cur;
    }
    const result = prev1[len2];
    return result <= limit ? result : limit + 1;
  }
  function prismCorrectWord(word, counts, trie) {
    if (counts.has(word) || word.length < 4 || /^\d+$/.test(word)) return word;
    const limit = word.length <= 5 ? 1 : 2;
    let best = word;
    let bestScore = 0;
    for (const [candidate, count] of counts) {
      if (Math.abs(candidate.length - word.length) > limit) continue;
      const distance = prismEditDistance(word, candidate, limit);
      if (distance > 0 && distance <= limit) {
        const score = count / (distance * distance);
        if (score > bestScore || (score === bestScore && bestScore > 0 && candidate < best)) {
          best = candidate;
          bestScore = score;
        }
      }
    }
    return best;
  }

  function prismSuggest(index, query) {
    const parsed = prismParseQuery(query);
    const {counts, trie} = prismSpellingData(index);
    let changed = false;
    const wordsOut = [];
    for (const [raw] of parsed.pairs) {
      const word = prismCorrectWord(raw, counts, trie);
      if (word !== raw) changed = true;
      if (word) wordsOut.push(word);
    }
    if (!changed) return null;
    if (parsed.phrases.length) wordsOut.push(parsed.phrases.map(phrase => '"' + phrase + '"').join(' '));
    for (const site of parsed.sites || []) wordsOut.push('site:' + site);
    for (const value of parsed.after || []) wordsOut.push('after:' + value);
    for (const value of parsed.before || []) wordsOut.push('before:' + value);
    const suggestion = wordsOut.join(' ').trim();
    if (!suggestion || suggestion.toLowerCase() === parsed.query.toLowerCase()) return null;
    return suggestion;
  }

  async function prismLoadSynonyms() {
    if (prismSynonymsCache) return prismSynonymsCache;
    try {
      const response = await fetch('synonyms.json');
      const data = await response.json();
      const map = new Map();
      for (const group of (data.groups || [])) {
        const tokens = (group || []).map(item => String(item).toLowerCase());
        for (const token of tokens) {
          if (!map.has(token)) map.set(token, []);
          for (const other of tokens) {
            if (other !== token && !map.get(token).includes(other)) map.get(token).push(other);
          }
        }
      }
      prismSynonymsCache = map;
    } catch {
      prismSynonymsCache = new Map();
    }
    return prismSynonymsCache;
  }
  function privacyShieldOn() {
    try { return typeof window.prismPrivacyEnabled === 'function' && !!window.prismPrivacyEnabled(); } catch { return false; }
  }
  function prismClickCounts(query) {
    const normalized = String(query || '').trim().toLowerCase().slice(0, 200);
    const result = new Map();
    if (!normalized || privacyShieldOn()) return result;
    try {
      const raw = localStorage.getItem('prism-clicks');
      if (!raw) return result;
      const data = JSON.parse(raw);
      const bucket = data && data[normalized];
      if (bucket && typeof bucket === 'object') {
        for (const [key, value] of Object.entries(bucket)) result.set(Number(key), Number(value) || 0);
      }
    } catch {}
    return result;
  }
  function prismRecordClick(query, docId) {
    const normalized = String(query || '').trim().toLowerCase().slice(0, 200);
    if (!normalized || privacyShieldOn()) return;
    const id = Number(docId);
    if (!Number.isFinite(id) || id < 0) return;
    let data = {};
    try { data = JSON.parse(localStorage.getItem('prism-clicks') || '{}'); } catch { data = {}; }
    if (!data || typeof data !== 'object') data = {};
    if (!data[normalized] || typeof data[normalized] !== 'object') data[normalized] = {};
    data[normalized][id] = (Number(data[normalized][id]) || 0) + 1;
    // cap entries: keep 500 most recent buckets by simple key count
    const keys = Object.keys(data);
    if (keys.length > 500) {
      for (const oldKey of keys.slice(0, keys.length - 500)) delete data[oldKey];
    }
    try { localStorage.setItem('prism-clicks', JSON.stringify(data)); } catch {}
    // server mode: best-effort POST
    try {
      fetch('/api/click', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({query: normalized, doc_id: id})}).catch(() => {});
    } catch {}
  }
  window.prismRecordClick = prismRecordClick;
  window.prismResetLearnedRankings = function () { try { localStorage.removeItem('prism-clicks'); } catch {} };
  let prismSynonymsCache = null;
  async function prismFallback(query, limit) {
    const index = await loadPrismIndex();
    const synonyms = await prismLoadSynonyms();
    const started = (typeof performance !== 'undefined' ? performance.now() : Date.now());
    let docs = searchPrismIndex(index, query, limit, synonyms);
    let correctedQuery = null;
    const suggestion = prismSuggest(index, query);
    const parsed = prismParseQuery(query);
    if (!docs.length && suggestion && suggestion.toLowerCase() !== String(query || '').trim().toLowerCase()) {
      const correctedDocs = searchPrismIndex(index, suggestion, limit, synonyms);
      if (correctedDocs.length) {
        docs = correctedDocs;
        if ((parsed.pairs || []).length <= 1) correctedQuery = suggestion;
      }
    }
    const tookMs = Math.round(((typeof performance !== 'undefined' ? performance.now() : Date.now()) - started) * 10) / 10;
    let answer = null;
    if (docs.length) {
      const base = extractiveAnswer(docs.slice(0, 5), correctedQuery || query);
      if (base) {
        answer = {
          ...base,
          kind: 'index',
          label: 'Prism',
          note: "Selected from Prism's own web index. Open the linked pages to check details."
        };
      }
    }
    return {docs, answer, suggestion: correctedQuery ? query : suggestion, corrected_query: correctedQuery, original_query: correctedQuery ? query : null, called: true, took_ms: tookMs};
  }

  async function wikipediaFallback(query, limit = 5) {
    const clean = String(query || '').trim().slice(0, 120);
    if (!clean) return {docs: [], called: false};
    const hasBangla = /[\u0980-\u09FF]/.test(clean);
    const hosts = hasBangla ? ['en.wikipedia.org', 'bn.wikipedia.org'] : ['en.wikipedia.org'];
    const parsed = prismParseQuery(clean);
    const terms = parsed.terms || [];
    const groups = parsed.groups || [];
    const docs = [];
    const seenUrls = new Set();
    try {
      for (const host of hosts) {
        if (docs.length >= limit) break;
        const params = new URLSearchParams({
          action: 'query', generator: 'search', gsrsearch: clean,
          gsrlimit: String(Math.max(1, Math.min(limit, 10))),
          prop: 'extracts|info', exintro: '1', explaintext: '1', inprop: 'url',
          format: 'json', origin: '*'
        });
        const options = {headers: {'Accept': 'application/json'}};
        if (typeof AbortSignal !== 'undefined' && AbortSignal.timeout) options.signal = AbortSignal.timeout(5000);
        const response = await fetch('https://' + host + '/w/api.php?' + params.toString(), options);
        if (!response.ok) continue;
        const payload = await response.json();
        const pages = payload && payload.query && payload.query.pages ? Object.values(payload.query.pages) : [];
        const lang = host.split('.')[0];
        for (const page of pages) {
          if (!page || typeof page !== 'object' || docs.length >= limit) continue;
          const title = String(page.title || '').trim();
          const extract = String(page.extract || '').trim().slice(0, 700);
          const pageUrl = String(page.fullurl || (title ? 'https://' + host + '/wiki/' + encodeURIComponent(title.replace(/ /g, '_')) : '')).trim();
          if (!title || !extract || !/^https?:\/\//i.test(pageUrl)) continue;
          if (seenUrls.has(pageUrl)) continue;
          const stemmed = new Set(prismExpandedKeys(title + ' ' + extract));
          const hasTerm = term => (parsed.variants && (parsed.variants.get(term) || [term]) || [term]).some(key => stemmed.has(key));
          const relaxed = host.startsWith('bn.') && hasBangla;
          if (terms.length) {
            const ok = relaxed ? terms.some(hasTerm) : terms.every(hasTerm);
            if (!ok) continue;
          }
          if (groups.length) {
            const ok = relaxed ? groups.some(group => group.some(hasTerm)) : groups.some(group => group.every(hasTerm));
            if (!ok) continue;
          }
          seenUrls.add(pageUrl);
          docs.push({
            url: pageUrl, domain: host, title, description: extract, snippet: extract, text: extract,
            provider: 'Wikipedia', language: lang, site_name: 'Wikipedia', fetched_at: '',
            favicon: 'https://' + host + '/static/favicon/wikipedia.ico'
          });
        }
      }
      return {docs, called: true};
    } catch {
      return {docs: [], called: true};
    }
  }

  function cleanDictionaryWord(raw) {
    let word = String(raw || '').trim().replace(/\s+/g, ' ');
    word = word.replace(/^[\s"'“”‘’]+|[\s"'“”‘’]+$/g, '')
      .replace(/[?.!。？！,;:]+$/g, '')
      .replace(/^[\s'’\-]+|[\s'’\-]+$/g, '')
      .toLowerCase();
    if (!word || word.length > 60) return '';
    if (!DICTIONARY_WORD_RE.test(word) || !DICTIONARY_LETTER_RE.test(word)) return '';
    return word;
  }

  function dictionaryWord(query) {
    const text = String(query || '').trim().replace(/\s+/g, ' ');
    if (IDIOM_DEFINITIONS[text.toLowerCase()]) return text.toLowerCase();
    if (!text || text.length > 60) return '';
    for (const pattern of DICTIONARY_PATTERNS) {
      const match = pattern.exec(text);
      if (match) return cleanDictionaryWord(match[1]);
    }
    return cleanDictionaryWord(text);
  }

  const dictionaryCache = new Map();

  function dictionaryLanguageInfo(code) {
    const info = DICTIONARY_LANGUAGES[code];
    return info ? {code, name: info.name, native: info.native} : {code, name: code, native: code};
  }

  function detectDictionaryLanguage(word) {
    const text = String(word || '');
    if (/[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFF]/.test(text)) {
      if (/[ٹڈڑںےھۓ۔]/.test(text)) return 'ur';
      if (/[پچژگکی]/.test(text)) return 'fa';
      return 'ar';
    }
    for (const [pattern, code] of DICTIONARY_SCRIPT_TESTS) {
      if (pattern.test(text)) return code;
    }
    if (/[ơưđạảấầẩẫậẹẻẽếềểễệỉịọỏốồổỗộớờởỡợụủứừửữựỳỵỷỹ]/i.test(text)) return 'vi';
    return 'en';
  }

  function dictionaryLanguage(word, requested) {
    const code = String(requested || 'auto').trim().toLowerCase();
    return has(DICTIONARY_LANGUAGES, code) ? code : detectDictionaryLanguage(word);
  }

  function cleanWordList(value, limit = 12) {
    if (!Array.isArray(value)) return [];
    const result = [];
    const seen = new Set();
    for (const item of value) {
      const raw = item && typeof item === 'object' ? (item.word || item.text || '') : item;
      const wordText = cleanText(raw, 40);
      if (wordText && !seen.has(wordText.toLowerCase())) {
        seen.add(wordText.toLowerCase());
        result.push(wordText);
      }
      if (result.length >= limit) break;
    }
    return result;
  }

  function pickAudio(items) {
    if (!Array.isArray(items)) return '';
    for (const item of items) {
      if (!item || typeof item !== 'object') continue;
      let audio = String(item.audio || '').trim();
      if (!audio) continue;
      if (audio.startsWith('//')) audio = 'https:' + audio;
      if (/^https?:\/\//.test(audio)) return audio.slice(0, 300);
    }
    return '';
  }

  function pushUnique(list, values, limit = 8) {
    for (const value of values) {
      if (list.length >= limit) break;
      if (!list.some(item => item.toLowerCase() === value.toLowerCase())) list.push(value);
    }
  }

  function buildDictionaryAnswer(word, payload, language = 'en') {
    const entries = (Array.isArray(payload) ? payload : [])
      .filter(item => item && Array.isArray(item.meanings) && item.meanings.length);
    if (!entries.length) return null;
    const display = cleanText(entries[0].word || word, 60) || word;
    let phonetic = '';
    let audio = '';
    for (const entry of entries) {
      if (!phonetic) phonetic = cleanText(entry.phonetic || '', 40);
      const phonetics = entry.phonetics || [];
      if (!phonetic) {
        const hit = phonetics.find(item => item && item.text);
        if (hit) phonetic = cleanText(hit.text, 40);
      }
      if (!audio) audio = pickAudio(phonetics);
    }
    const meanings = [];
    const byPart = new Map();
    const synonyms = [];
    const antonyms = [];
    let total = 0;
    for (const entry of entries) {
      for (const meaning of entry.meanings) {
        if (!meaning || meanings.length >= 6 || total >= 12) continue;
        const part = cleanText(meaning.partOfSpeech || '', 30) || 'word';
        let target = byPart.get(part);
        if (!target) {
          if (meanings.length >= 6) continue;
          target = {part_of_speech: part, definitions: [], synonyms: [], antonyms: []};
          byPart.set(part, target);
          meanings.push(target);
        }
        const partWords = cleanWordList(meaning.synonyms);
        const partOpposites = cleanWordList(meaning.antonyms);
        for (const item of meaning.definitions || []) {
          if (!item || !item.definition || target.definitions.length >= 4 || total >= 12) continue;
          const definition = cleanText(item.definition, 400);
          if (!definition) continue;
          const entryDef = {definition};
          const example = cleanText(item.example || '', 240);
          if (example) entryDef.example = example;
          target.definitions.push(entryDef);
          total += 1;
          partWords.push(...cleanWordList(item.synonyms));
          partOpposites.push(...cleanWordList(item.antonyms));
        }
        pushUnique(target.synonyms, partWords, 8);
        pushUnique(target.antonyms, partOpposites, 8);
        pushUnique(synonyms, target.synonyms, 12);
        pushUnique(antonyms, target.antonyms, 12);
      }
    }
    const kept = meanings.filter(item => item.definitions.length);
    if (!kept.length) return null;
    const first = kept[0];
    const text = display + ' (' + first.part_of_speech + '): ' + first.definitions[0].definition;
    const url = 'https://en.wiktionary.org/wiki/' + encodeURIComponent(display.toLowerCase().replace(/ /g, '_'));
    return {
      kind: 'dictionary',
      label: 'Dictionary',
      word: display,
      phonetic,
      audio,
      language: dictionaryLanguageInfo(language),
      meanings: kept,
      synonyms,
      antonyms,
      text,
      citations: [{title: 'Wiktionary: ' + display, url, domain: 'en.wiktionary.org'}],
      note: 'Definitions from Wiktionary, through the Free Dictionary API. Check the source for more senses.'
    };
  }

  function pickSupportedDictionaryLanguage(payload) {
    const entries = payload && Array.isArray(payload.entries) ? payload.entries : [];
    const usable = entries.filter(item => item && item.language && Array.isArray(item.senses)
      && item.senses.some(sense => sense && sense.definition));
    for (const skipEnglish of [true, false]) {
      for (const item of usable) {
        const code = String(item.language.code || '').toLowerCase();
        if (!has(DICTIONARY_LANGUAGES, code)) continue;
        if (skipEnglish && code === 'en') continue;
        return code;
      }
    }
    return '';
  }

  function buildFreedictionaryAnswer(word, payload, language) {
    if (!payload || typeof payload !== 'object') return null;
    const rawEntries = Array.isArray(payload.entries) ? payload.entries : [];
    const usable = rawEntries.filter(item => item && Array.isArray(item.senses));
    let entries = usable.filter(item => item.language && String(item.language.code || '').toLowerCase() === language);
    if (!entries.length) entries = usable;
    if (!entries.length) return null;
    const entryLang = entries[0].language && typeof entries[0].language === 'object' ? entries[0].language : {};
    const actual = String(entryLang.code || language).toLowerCase();
    const info = has(DICTIONARY_LANGUAGES, actual)
      ? dictionaryLanguageInfo(actual)
      : {code: actual, name: String(entryLang.name || actual), native: String(entryLang.name || actual)};
    const display = cleanText(payload.word || word, 60) || word;
    let phonetic = '';
    let audio = '';
    for (const entry of entries) {
      for (const item of entry.pronunciations || []) {
        if (!item || typeof item !== 'object') continue;
        if (!phonetic && String(item.type || '').toLowerCase() === 'ipa' && item.text) phonetic = cleanText(item.text, 40);
        if (!audio) audio = pickAudio([item]);
      }
      if (phonetic && audio) break;
    }
    const meanings = [];
    const byPart = new Map();
    const synonyms = [];
    const antonyms = [];
    let total = 0;
    for (const entry of entries) {
      for (const sense of entry.senses || []) {
        if (!sense || meanings.length >= 6 || total >= 12) continue;
        const part = cleanText(entry.partOfSpeech || '', 30) || 'word';
        let target = byPart.get(part);
        if (!target) {
          if (meanings.length >= 6) continue;
          target = {part_of_speech: part, definitions: [], synonyms: [], antonyms: []};
          byPart.set(part, target);
          meanings.push(target);
        }
        if (!sense.definition || target.definitions.length >= 4 || total >= 12) continue;
        const definition = cleanText(sense.definition, 400);
        if (!definition) continue;
        const entryDef = {definition};
        const example = Array.isArray(sense.examples)
          ? sense.examples.map(item => cleanText(item, 240)).find(Boolean) : '';
        if (example) entryDef.example = example;
        target.definitions.push(entryDef);
        total += 1;
        pushUnique(target.synonyms, cleanWordList(sense.synonyms), 8);
        pushUnique(target.antonyms, cleanWordList(sense.antonyms), 8);
        pushUnique(synonyms, target.synonyms, 12);
        pushUnique(antonyms, target.antonyms, 12);
      }
    }
    const kept = meanings.filter(item => item.definitions.length);
    if (!kept.length) return null;
    const first = kept[0];
    const text = display + ' (' + first.part_of_speech + '): ' + first.definitions[0].definition;
    let url = String(payload.source && payload.source.url || '');
    if (!/^https:\/\/en\.wiktionary\.org\//.test(url)) {
      url = 'https://en.wiktionary.org/wiki/' + encodeURIComponent(display.toLowerCase().replace(/ /g, '_'));
    }
    const domain = domainFromUrl(url) || 'en.wiktionary.org';
    return {
      kind: 'dictionary',
      label: 'Dictionary',
      word: display,
      phonetic,
      audio,
      language: info,
      meanings: kept,
      synonyms,
      antonyms,
      text,
      citations: [{title: 'Wiktionary: ' + display, url, domain}],
      note: 'Definitions from English Wiktionary, through Free Dictionary API (freedictionaryapi.com). Check the source for more senses.'
    };
  }

  async function geminiDictionaryAnswer(word, language) {
    try {
      const response = await fetch(DICTIONARY_AI_URL + '?word=' + encodeURIComponent(word) + '&lang=' + encodeURIComponent(language),
        {headers: {'Accept': 'application/json'}});
      if (!response.ok) return null;
      const entry = await response.json();
      const answer = buildDictionaryAnswer(word, [entry], language);
      if (!answer) return null;
      answer.citations = [];
      answer.note = 'AI-assisted definitions powered by Google Gemini.';
      return answer;
    } catch {
      return null;
    }
  }

  async function dictionaryFallback(query, rawLang = 'auto') {
    const word = dictionaryWord(query);
    if (!word) return {docs: [], answer: null, called: false};
    const idiom = IDIOM_DEFINITIONS[word];
    if (idiom) {
      const answer = {
        kind: 'dictionary', label: 'Dictionary', word: idiom.word, phonetic: idiom.phonetic,
        audio: '', language: idiom.language, meanings: idiom.meanings,
        synonyms: idiom.synonyms, antonyms: idiom.antonyms, text: idiom.text,
        citations: [{title: 'Idiom: ' + idiom.word, url: 'https://en.wiktionary.org/wiki/' + encodeURIComponent(idiom.word.replace(/ /g, '_')), domain: 'en.wiktionary.org'}],
        note: idiom.note
      };
      return {docs: [], answer, called: true};
    }
    const requested = String(rawLang || 'auto').trim().toLowerCase();
    const language = dictionaryLanguage(word, requested);
    const key = language + ':' + word;
    if (dictionaryCache.has(key)) return {docs: [], answer: dictionaryCache.get(key), called: true};
    const fetchJson = async url => {
      const response = await fetch(url, {headers: {'Accept': 'application/json'}});
      if (response.status === 404) return null;
      if (!response.ok) throw new Error('Dictionary request failed.');
      return response.json();
    };
    let answer = await geminiDictionaryAnswer(word, language);
    if (!answer && language === 'en') {
      try {
        const payload = await fetchJson(DICTIONARY_API + encodeURIComponent(word));
        if (payload) answer = buildDictionaryAnswer(word, payload);
      } catch {
        answer = null;
      }
    }
    if (!answer) {
      const payload = await fetchJson(MULTI_DICTIONARY_API + language + '/' + encodeURIComponent(word));
      if (payload) answer = buildFreedictionaryAnswer(word, payload, language);
    }
    if (!answer && !has(DICTIONARY_LANGUAGES, requested)) {
      const payload = await fetchJson(MULTI_DICTIONARY_API + 'all/' + encodeURIComponent(word));
      const fallbackLanguage = pickSupportedDictionaryLanguage(payload);
      if (fallbackLanguage) answer = buildFreedictionaryAnswer(word, payload, fallbackLanguage);
    }
    if (dictionaryCache.size >= 200) dictionaryCache.delete(dictionaryCache.keys().next().value);
    dictionaryCache.set(key, answer);
    return {docs: [], answer, called: true};
  }

  async function weatherFallback(query) {
    if (!WEATHER_RE.test(query) || dictionaryWord(query)) return {docs: [], answer: null, called: false};
    let location = '';
    const match = query.match(/\b(?:in|for|at)\s+([A-Za-z0-9À-ÿ][\w .,'\-]{1,60}?)(?:\s+(?:today|now|tomorrow|this week|right now|tonight))?\s*[?]?$/i);
    if (match) {
      location = match[1].replace(/^[ .,?]+|[ .,?]+$/g, '');
    } else {
      location = query.replace(/\b(weather|forecast|temperature|today|now|tomorrow|right now|what is the|what's the|how hot is it|how cold is it|in|at|for)\b/gi, ' ')
        .replace(/\s+/g, ' ').replace(/^[ ?.]+|[ ?.]+$/g, '');
      if (location && location === location.toLowerCase()) return {docs: [], answer: null, called: false};
    }
    if (!location || location.length > 80) return {docs: [], answer: null, called: false};
    const response = await fetch('https://wttr.in/' + encodeURIComponent(location) + '?format=j1', {headers: {'Accept': 'application/json'}});
    if (!response.ok) throw new Error('Weather request failed.');
    const payload = await response.json();
    const current = (payload.current_condition || [{}])[0];
    const place = location.trim().toLowerCase().replace(/\b\w/g, letter => letter.toUpperCase()) ||
      (((payload.nearest_area || [{}])[0].areaName || [{}])[0].value) || location;
    const desc = (((current.weatherDesc || [{}])[0]).value) || 'current conditions';
    const tempC = current.temp_C;
    if (tempC === undefined || tempC === null) throw new Error('Weather source returned no temperature.');
    let text = 'Right now in ' + place + ': ' + desc.toLowerCase() + ', ' + tempC + '°C (' + current.temp_F +
      '°F). It feels like ' + current.FeelsLikeC + '°C. Humidity is ' + current.humidity + '% and wind is ' +
      current.windspeedKmph + ' km/h.';
    const days = payload.weather || [];
    if (days.length) {
      text += " Today's forecast range is " + (days[0].mintempC ?? '?') + '°C to ' + (days[0].maxtempC ?? '?') + '°C.';
    }
    text += ' Observed at ' + (current.observation_time || 'an unknown time') + ' local time.';
    const url = 'https://wttr.in/' + encodeURIComponent(location);
    const doc = liveDoc(url, 'Current weather in ' + place, text, '', 'wttr.in');
    const answer = {
      text,
      citations: [{title: 'wttr.in weather for ' + place, url, domain: 'wttr.in'}],
      kind: 'weather',
      label: 'Live weather',
      note: 'Current conditions from wttr.in. Forecasts are estimates; check your local weather service for warnings.'
    };
    return {docs: doc ? [doc] : [], answer, called: true};
  }

  async function movieFallback(query) {
    const match = String(query || '').trim().match(/^(?:movie|movies)\s+(.+)$/i);
    if (!match) return {docs: [], answer: null, called: false};
    const title = match[1].trim().replace(/[?.]+$/g, '');
    if (!title || title.length > 120) return {docs: [], answer: null, called: false};
    const url = 'https://prism-dict.arefin-nabil-988.workers.dev/api/movie?q=' + encodeURIComponent(title);
    try {
      const response = await fetch(url, {headers: {'Accept': 'application/json'}});
      if (!response.ok) return {docs: [], answer: null, called: true};
      const payload = await response.json();
      const docs = Array.isArray(payload && payload.docs) ? payload.docs : [];
      const answer = payload && payload.answer ? payload.answer : null;
      return {docs, answer, called: true};
    } catch (error) {
      return {docs: [], answer: null, called: true, error: String(error && error.message || error).slice(0, 180)};
    }
  }

  const CURRENCY_NAMES_JS = {
    dollar: 'USD', dollars: 'USD', usd: 'USD', '$': 'USD',
    euro: 'EUR', euros: 'EUR', eur: 'EUR', '€': 'EUR',
    pound: 'GBP', pounds: 'GBP', gbp: 'GBP', '£': 'GBP',
    taka: 'BDT', bdt: 'BDT', '৳': 'BDT',
    rupee: 'INR', rupees: 'INR', inr: 'INR', '₹': 'INR',
    yen: 'JPY', jpy: 'JPY', '¥': 'JPY',
    cad: 'CAD', aud: 'AUD', sgd: 'SGD', hkd: 'HKD', nzd: 'NZD',
    eur: 'EUR', gbp: 'GBP', usd: 'USD'
  };
  function currencyCodeJs(token) {
    const t = String(token || '').trim().toLowerCase();
    if (CURRENCY_NAMES_JS[t]) return CURRENCY_NAMES_JS[t];
    const up = String(token || '').trim().toUpperCase();
    if (up.length === 3 && /^[A-Z]+$/.test(up)) return up;
    return '';
  }
  async function currencyFallback(query) {
    const text = String(query || '').trim().replace(/[?]+$/g, '').trim();
    const match = text.match(/^(-?\d+(?:\.\d+)?)\s*(.+?)\s+(?:to|in|into)\s+(.+)$/i) ||
      text.match(/^convert\s+(-?\d+(?:\.\d+)?)\s*(.+?)\s+(?:to|in|into)\s+(.+)$/i);
    if (!match) return {docs: [], answer: null, called: false};
    const amount = parseFloat(match[1]);
    const src = currencyCodeJs(match[2]);
    const dst = currencyCodeJs(match[3]);
    if (!src || !dst) return {docs: [], answer: null, called: false};
    if (src === dst) {
      return {docs: [], answer: {text: amount + ' ' + src + ' = ' + amount + ' ' + dst + '.', citations: [], kind: 'currency', label: 'Currency conversion', note: 'Same currency.', date: ''}, called: true};
    }
    const cacheKey = 'prism-currency-' + src + '-' + dst;
    let cached = null;
    try {
      const raw = localStorage.getItem(cacheKey);
      if (raw) {
        const parsed = JSON.parse(raw);
        if (parsed && parsed.expires && Date.now() < parsed.expires) cached = parsed.data;
      }
    } catch {}
    if (!cached) {
      try {
        const response = await fetch('https://api.frankfurter.dev/v2/rate/' + src + '/' + dst, {headers: {'Accept': 'application/json'}});
        if (!response.ok) throw new Error('Currency request failed.');
        const payload = await response.json();
        let rate = payload && payload.rate;
        let date = payload && payload.date;
        if (rate === undefined || rate === null) {
          const r2 = await fetch('https://api.frankfurter.dev/v2/rates?base=' + src + '&quotes=' + dst, {headers: {'Accept': 'application/json'}});
          const p2 = await r2.json();
          const item = Array.isArray(p2) ? p2[0] : p2;
          rate = item && item.rate;
          date = (item && item.date) || date;
        }
        if (rate === null || rate === undefined) throw new Error('No rate.');
        cached = {rate: Number(rate), date: String(date || '')};
        try { localStorage.setItem(cacheKey, JSON.stringify({data: cached, expires: Date.now() + 8 * 60 * 60 * 1000})); } catch {}
      } catch (error) {
        return {docs: [], answer: null, called: true, error: String(error && error.message || error).slice(0, 180)};
      }
    }
    const result = amount * cached.rate;
    const answer = {
      text: amount + ' ' + src + ' = ' + result + ' ' + dst + ' (rate ' + cached.rate + ').',
      citations: [{title: 'Frankfurter', url: 'https://www.frankfurter.app/', domain: 'frankfurter.dev'}],
      kind: 'currency',
      label: 'Currency conversion',
      note: 'Daily central-bank reference rate from Frankfurter (ECB data). Not a live tick quote.',
      rate: cached.rate,
      date: cached.date,
      amount: amount,
      from: src,
      to: dst
    };
    return {docs: [], answer, called: true};
  }

  async function timeZoneFallback(query) {
    const text = String(query || '').trim();
    const lower = text.toLowerCase();
    const CITY_TO_IANA = {
      tokyo: 'Asia/Tokyo', dhaka: 'Asia/Dhaka', london: 'Europe/London', paris: 'Europe/Paris',
      berlin: 'Europe/Berlin', dubai: 'Asia/Dubai', singapore: 'Asia/Singapore', sydney: 'Australia/Sydney',
      mumbai: 'Asia/Kolkata', delhi: 'Asia/Kolkata', kolkata: 'Asia/Kolkata', beijing: 'Asia/Shanghai',
      shanghai: 'Asia/Shanghai', seoul: 'Asia/Seoul', moscow: 'Europe/Moscow', 'new york': 'America/New_York',
      chicago: 'America/Chicago', 'los angeles': 'America/Los_Angeles', toronto: 'America/Toronto'
    };
    let match = lower.match(/\b(?:time (?:in|at|for)|current time (?:in|at|for)|what time is it in|clock in)\s+(.+)$/);
    if (!match && lower.endsWith(' time')) match = lower.match(/^(.+?)\s+time$/);
    if (!match) return {docs: [], answer: null, called: false};
    const place = match[1].trim().replace(/[.,]/g, '');
    const iana = CITY_TO_IANA[place] || place.replace(/ /g, '_');
    let formatter;
    try { formatter = new Intl.DateTimeFormat('en-US', {timeZone: iana, weekday: 'long', month: 'long', day: 'numeric', year: 'numeric', hour: 'numeric', minute: '2-digit', hour12: true}); }
    catch (e) { return {docs: [], answer: null, called: false}; }
    const now = new Date();
    const formatted12 = formatter.format(now);
    const formatted24 = new Intl.DateTimeFormat('en-US', {timeZone: iana, hour: '2-digit', minute: '2-digit', hour12: false}).format(now);
    const offsetMinutes = -new Date(new Intl.DateTimeFormat('en-US', {timeZone: iana, timeZoneName: 'shortOffset'}).format(now)).getTimezoneOffset();
    // fallback offset via formatToParts
    let offsetLabel = '';
    try {
      const parts = new Intl.DateTimeFormat('en-US', {timeZone: iana, timeZoneName: 'shortOffset'}).formatToParts(now);
      const tzPart = parts.find(p => p.type === 'timeZoneName');
      offsetLabel = tzPart ? tzPart.value : '';
    } catch {}
    const answer = {text: 'Current time in ' + place.replace(/\b\w/g, c => c.toUpperCase()) + ': ' + formatted12 + ' (' + formatted24 + '), ' + offsetLabel + '.', citations: [], kind: 'time', label: 'Time zone', note: 'Time from your browser clock. 12-hour and 24-hour formats shown.'};
    return {docs: [], answer, called: true};
  }

  async function stockFallback(query) {
    const symbolMatch = String(query || '').match(/\$([A-Za-z][A-Za-z0-9.]{0,9})/) ||
      String(query || '').toLowerCase().match(/\b(?:stock|share|price of|quote for)\s+([a-z][a-z0-9.]{0,9})\b/) ||
      String(query || '').toLowerCase().match(/^([a-z][a-z0-9.]{0,9})\s+stock$/);
    const symbol = symbolMatch ? symbolMatch[1].toUpperCase() : '';
    if (!symbol) return {docs: [], answer: null, called: false};
    const proxy = (typeof window !== 'undefined' && window.STOCK_PROXY_URL) ? window.STOCK_PROXY_URL : '';
    if (proxy) {
      try {
        const response = await fetch(proxy + (proxy.includes('?') ? '&' : '?') + 'symbol=' + encodeURIComponent(symbol), {headers: {'Accept': 'application/json'}});
        if (response.ok) {
          const payload = await response.json();
          const data = payload && (payload.data || payload);
          if (data && data.price !== undefined) {
            const answer = {text: (data.name || symbol) + ' (' + symbol + '): ' + data.price + ' ' + (data.currency || '') + '.', citations: [], kind: 'stock', label: 'Stock quote', note: data.disclaimer || 'Delayed quote.', data: data};
            return {docs: [], answer, called: true};
          }
        }
      } catch {}
    }
    const answer = {text: 'Open a ticker page for ' + symbol + '.', citations: [{title: symbol, url: 'https://finance.yahoo.com/quote/' + symbol, domain: 'finance.yahoo.com'}], kind: 'stock', label: 'Stock lookup', note: 'No stock API key configured. Showing a ticker link instead.', symbol: symbol};
    return {docs: [], answer, called: true};
  }

  async function redditFallback(query, rawLimit = 20) {
    const limit = Math.max(1, Math.min(parseInt(rawLimit, 10) || 10, 25));
    try {
      const response = await fetch(REDDIT_URL + '?q=' + encodeURIComponent(query) + '&limit=' + limit,
        {headers: {'Accept': 'application/json'}});
      if (!response.ok) return {docs: [], called: false};
      const payload = await response.json();
      const items = Array.isArray(payload && payload.docs) ? payload.docs
        : (Array.isArray(payload && payload.results) ? payload.results
          : (Array.isArray(payload && payload.posts) ? payload.posts : []));
      const docs = items.map(item => liveDoc(
        item && (item.url || item.permalink || item.link),
        item && (item.title || ''),
        item && (item.description || item.selftext || item.title || ''),
        item && (item.published || item.created || ''),
        'Reddit'
      )).filter(Boolean);
      for (const doc of docs) doc.domain = doc.domain || 'reddit.com';
      return {docs, called: true};
    } catch {
      return {docs: [], called: false};
    }
  }

  function extractiveAnswer(docs, query) {
    if (!docs.length) return null;
    const terms = prismTokenize(query);
    const termSet = new Set(terms);
    const picks = [];
    for (const doc of docs.slice(0, 5)) {
      let best = null;
      let bestScore = 0;
      // Description sentences first; body sentences are a fallback (penalised).
      for (const [sourceText, penalty] of [[doc.description || '', 0], [doc.text || '', 0.1]]) {
        if (sourceText.length < 35) continue;
        const sentences = sourceText.split(/(?<=[.!?])\s+/).map(item => item.trim()).filter(item => item.length >= 30);
        for (const sentence of sentences) {
          const lower = sentence.toLowerCase();
          const stems = prismExpandedKeys(sentence);
          const overlap = terms.length ? stems.filter(stem => termSet.has(stem)).length : 0;
          const distinct = terms.length ? new Set(stems.filter(stem => termSet.has(stem))).size : 0;
          if (terms.length && !distinct) continue;
          let score = (distinct / Math.max(terms.length, 1)) + (terms.length && lower.includes(terms.join(' ')) ? 0.35 : 0) - penalty;
          if (stems.length && (termSet.has(stems[0]) || (stems[0] === 'the' && stems.length > 1 && termSet.has(stems[1])))) score += 0.3;
          if (/\b(is|are|was|were|refers to|means|defined as|offers|allows|describes|process by which|consists of)\b/.test(lower)) score += 0.45;
          if (/^(learn|in this article|read more|discover|explore|find)\b/.test(lower)) score -= 0.45;
          if (score > bestScore) { best = sentence; bestScore = score; }
        }
      }
      if (best && bestScore > 0) picks.push({score: bestScore, sentence: best, doc});
    }
    if (!picks.length) return null;
    picks.sort((a, b) => b.score - a.score);
    const chosen = [];
    const seen = new Set();
    for (const pick of picks) {
      const key = pick.sentence.toLowerCase().slice(0, 100);
      if (seen.has(key) || chosen.some(item => item.doc.url === pick.doc.url)) continue;
      seen.add(key);
      chosen.push(pick);
      if (chosen.length === 2) break;
    }
    if (!chosen.length) return null;
    const text = chosen.map((pick, index) => {
      const sentence = pick.sentence;
      const base = (sentence.endsWith('…') || sentence.endsWith('...')) ? sentence.replace(/[ .…]+$/, '') + '…' : sentence.trim();
      return base + ' [' + (index + 1) + ']';
    }).join(' ');
    return {
      text,
      citations: chosen.map(pick => ({title: pick.doc.title, url: pick.doc.url, domain: pick.doc.domain})),
      kind: 'excerpts',
      label: 'Top passages',
      note: 'These sentences are copied from the linked pages. They are not a generated summary. Open the links to check context.'
    };
  }

  /* ---------- Math solver ---------- */

  const MATH_CONSTANTS = {pi: Math.PI, e: Math.E, tau: Math.PI * 2};
  const MATH_PREC = {'+': 1, '-': 1, '*': 2, '/': 2, '//': 2, '%': 2, '^': 3};
  const MATH_FUNC_NAMES = 'sqrt|cbrt|sin|cos|tan|asin|acos|atan|sinh|cosh|tanh|ln|log|log10|log2|exp|abs|floor|ceil|factorial|fact|round|pow|min|max';

  class ParseError extends Error {}
  class CalcError extends Error {}

  const factorialFn = value => {
    if (value < 0 || Math.trunc(value) !== value || value > 170) throw new CalcError('Factorial needs a whole number from 0 to 170.');
    let result = 1;
    for (let i = 2; i <= value; i++) result *= i;
    return result;
  };

  const MATH_FUNCS = {
    sqrt: [Math.sqrt, 1, 1],
    cbrt: [Math.cbrt, 1, 1],
    sin: [Math.sin, 1, 1],
    cos: [Math.cos, 1, 1],
    tan: [Math.tan, 1, 1],
    asin: [Math.asin, 1, 1],
    acos: [Math.acos, 1, 1],
    atan: [Math.atan, 1, 1],
    sinh: [Math.sinh, 1, 1],
    cosh: [Math.cosh, 1, 1],
    tanh: [Math.tanh, 1, 1],
    ln: [Math.log, 1, 1],
    log: [(...args) => args.length === 1 ? Math.log10(args[0]) : Math.log(args[0]) / Math.log(args[1]), 1, 2],
    log10: [Math.log10, 1, 1],
    log2: [Math.log2, 1, 1],
    exp: [Math.exp, 1, 1],
    abs: [Math.abs, 1, 1],
    floor: [Math.floor, 1, 1],
    ceil: [Math.ceil, 1, 1],
    factorial: [factorialFn, 1, 1],
    fact: [factorialFn, 1, 1],
    round: [(value, digits = 0) => {
      const factor = 10 ** Math.trunc(digits);
      return Math.round(value * factor) / factor;
    }, 1, 2],
    pow: [(left, right) => applyBin('^', left, right), 2, 2],
    min: [(...args) => Math.min(...args), 2, 10],
    max: [(...args) => Math.max(...args), 2, 10]
  };

  function applyBin(op, left, right) {
    if (op === '+') return left + right;
    if (op === '-') return left - right;
    if (op === '*') return left * right;
    if (op === '/') {
      if (right === 0) throw new CalcError('Division by zero is undefined.');
      return left / right;
    }
    if (op === '//') {
      if (right === 0) throw new CalcError('Division by zero is undefined.');
      return Math.floor(left / right);
    }
    if (op === '%') {
      if (right === 0) throw new CalcError('Division by zero is undefined.');
      return left - Math.floor(left / right) * right;
    }
    if (op === '^') {
      if (Math.abs(right) > 1000) throw new CalcError('Exponent is too large.');
      if (left < 0 && !Number.isInteger(right)) throw new CalcError('This expression has no real value.');
      return left ** right;
    }
    throw new CalcError('Unsupported operator.');
  }

  function formatNumber(value) {
    if (typeof value !== 'number' || !Number.isFinite(value)) throw new CalcError('This expression has no real value.');
    if (Math.abs(value) < 1e-12) return '0';
    if (Number.isInteger(value) && Math.abs(value) < 1e15) return String(value);
    return Number(value.toPrecision(12)).toString();
  }

  function renderMath(node, parentPrec = 0, parentOp = '', isRight = false) {
    let text;
    let prec;
    if (node.kind === 'num') {
      text = formatNumber(node.value);
      prec = 5;
    } else if (node.kind === 'name') {
      text = node.name;
      prec = 5;
    } else if (node.kind === 'call') {
      text = node.func + '(' + node.args.map(arg => renderMath(arg)).join(', ') + ')';
      prec = 5;
    } else if (node.kind === 'un') {
      let inner = renderMath(node.left, 4);
      if (node.left.kind === 'un') inner = '(' + inner + ')';
      text = '-' + inner;
      prec = 4;
    } else {
      prec = MATH_PREC[node.op];
      let left = renderMath(node.left, prec, node.op, false);
      let right = renderMath(node.right, prec, node.op, true);
      if (node.op === '^' && node.left.kind === 'un') left = '(' + left + ')';
      text = left + ' ' + node.op + ' ' + right;
    }
    if (node.kind === 'bin' && prec < parentPrec) return '(' + text + ')';
    if (node.kind === 'bin' && prec === parentPrec) {
      if (isRight && ['-', '/', '//'].includes(parentOp)) return '(' + text + ')';
      if (!isRight && parentOp === '^' && node.op === '^') return '(' + text + ')';
    }
    return text;
  }

  class MathSolver {
    constructor(root) {
      this.root = root;
      this.steps = [];
    }

    solve() {
      this.evalNode(this.root);
      return this.root.value;
    }

    record(expression, value) {
      if (this.steps.length < 80) this.steps.push({op: expression + ' = ' + formatNumber(value), after: renderMath(this.root)});
    }

    toNumber(node, value) {
      if (typeof value !== 'number' || !Number.isFinite(value)) throw new CalcError('This expression has no real value.');
      node.kind = 'num';
      node.value = value;
      node.op = '';
      node.left = null;
      node.right = null;
      node.func = '';
      node.args = null;
      node.name = '';
    }

    evalNode(node) {
      if (node.kind === 'num') return;
      if (node.kind === 'name') {
        const before = node.name;
        const value = MATH_CONSTANTS[node.name];
        this.toNumber(node, value);
        this.record(before, value);
        return;
      }
      if (node.kind === 'un') {
        this.evalNode(node.left);
        this.toNumber(node, -node.left.value);
        return;
      }
      if (node.kind === 'bin') {
        this.evalNode(node.left);
        this.evalNode(node.right);
        const before = renderMath(node);
        const value = applyBin(node.op, node.left.value, node.right.value);
        this.toNumber(node, value);
        this.record(before, value);
        return;
      }
      if (node.kind === 'call') {
        for (const arg of node.args) this.evalNode(arg);
        const before = renderMath(node);
        const info = MATH_FUNCS[node.func];
        const value = info[0](...node.args.map(arg => arg.value));
        this.toNumber(node, value);
        this.record(before, value);
      }
    }
  }

  const calcError = (message, steps, note = 'Check the input and try again.') => ({
    text: message, steps, citations: [], kind: 'calculation', label: 'Step-by-step math solver', note
  });

  function stripMathPrefix(query) {
    let raw = String(query || '').trim();
    for (let i = 0; i < 2; i++) {
      raw = raw.replace(/^(?:please\s+|can you\s+|how (?:do|would|can) (?:i|you|we)\s+)?(?:solve|calculate|compute|evaluate|simplify)\b[\s:]*/i, '');
    }
    raw = raw.replace(ANSWER_PREFIXES, '').trim();
    raw = raw.replace(/^for\s+[a-z]\s*[:,]?\s*/i, '').trim();
    return raw;
  }

  function looksLikeMath(raw) {
    const text = raw.trim().toLowerCase();
    if (!text || text.length > 200) return false;
    const words = text.match(/[a-z]+/g) || [];
    for (const word of words) {
      if (has(MATH_FUNCS, word) || has(MATH_CONSTANTS, word) || word === 'of' || word === 'percent' || word.length === 1) continue;
      if (new RegExp('\\b' + escapeRegExp(word) + '\\s*\\(').test(text)) return true;
      return false;
    }
    const hasDigit = /\d/.test(text);
    const hasMathSymbol = /[=+\-*/^%()!−×÷]/.test(text);
    const hasMathWord = words.some(word => has(MATH_FUNCS, word) || has(MATH_CONSTANTS, word));
    const hasImplicitVariable = /\d\s*[a-z](?![a-z])/.test(text);
    if (hasDigit && (hasMathSymbol || hasMathWord || hasImplicitVariable)) return true;
    return text.includes('=') && words.length > 0;
  }

  function mathErrorMessage(raw) {
    const lower = raw.toLowerCase();
    let match;
    const funcPattern = /\b([a-z_][a-z0-9_]*)\s*\(/g;
    while ((match = funcPattern.exec(lower))) {
      if (!has(MATH_FUNCS, match[1]) && match[1].length > 1) {
        return "Unknown function '" + match[1] + "'. Try sqrt, sin, log, or another supported function.";
      }
    }
    const open = (raw.match(/\(/g) || []).length;
    const close = (raw.match(/\)/g) || []).length;
    if (open > close) return 'Check the parentheses. A closing parenthesis is missing.';
    if (close > open) return 'Check the parentheses. There is an extra closing parenthesis.';
    const stripped = raw.trim();
    if (/[+\-*/^%]\s*$/.test(stripped)) return 'The expression ends with an operator. Add a number after it.';
    if (/[+\-*/^%]\s*[*/^%]/.test(stripped)) return 'Check the operators. Two operators cannot follow each other like that.';
    return 'This math expression has a syntax error. Check the operators, parentheses, and numbers.';
  }

  function prepareMathText(raw, allowVariables = false) {
    let text = raw.replace(/−/g, '-').replace(/×/g, '*').replace(/÷/g, '/');
    text = text.replace(/(\d+(?:\.\d+)?)!/g, 'factorial($1)');
    text = text.replace(/(\d|\))\s*\(/g, '$1*(');
    text = text.replace(/\)\s*(\d)/g, ')*$1');
    text = text.replace(new RegExp('(\\d)\\s*(' + MATH_FUNC_NAMES + '|pi|tau)\\b', 'g'), '$1*$2');
    text = text.replace(new RegExp('\\)\\s*(' + MATH_FUNC_NAMES + '|pi|tau)\\b', 'g'), ')*$1');
    text = text.replace(/\b(pi|tau)\s*\(/g, '$1*(');
    if (allowVariables) {
      text = text.replace(/(\d)\s*([a-z])\b/g, '$1*$2');
      text = text.replace(/\)\s*([a-z])\b/g, ')*$1');
      text = text.replace(/(^|[^a-z])([a-z])\s*\(/g, '$1$2*(');
    }
    return text;
  }

  function tokenize(text) {
    const tokens = [];
    let index = 0;
    while (index < text.length) {
      const char = text[index];
      if (/\s/.test(char)) { index++; continue; }
      if (/[0-9.]/.test(char)) {
        const match = /^(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?/.exec(text.slice(index));
        if (!match) throw new ParseError('bad number');
        tokens.push({type: 'num', value: match[0]});
        index += match[0].length;
        continue;
      }
      if (/[a-zA-Z_]/.test(char)) {
        const match = /^[a-zA-Z_][a-zA-Z0-9_]*/.exec(text.slice(index));
        tokens.push({type: 'name', value: match[0].toLowerCase()});
        index += match[0].length;
        continue;
      }
      const pair = text.slice(index, index + 2);
      if (pair === '**' || pair === '//') {
        tokens.push({type: 'op', value: pair});
        index += 2;
        continue;
      }
      if ('+-*/^%(),!'.includes(char)) {
        tokens.push({type: 'op', value: char});
        index++;
        continue;
      }
      throw new ParseError('bad character');
    }
    tokens.push({type: 'eof', value: ''});
    return tokens;
  }

  class Parser {
    constructor(tokens, allowVariables) {
      this.tokens = tokens;
      this.pos = 0;
      this.allowVariables = allowVariables;
    }

    peek() { return this.tokens[this.pos]; }
    take() { return this.tokens[this.pos++]; }
    match(value) {
      if (this.peek().type === 'op' && this.peek().value === value) { this.pos++; return true; }
      return false;
    }
    parse() {
      const node = this.parseAdd();
      if (this.peek().type !== 'eof') throw new ParseError('unexpected token');
      return node;
    }
    parseAdd() {
      let left = this.parseMul();
      while (this.peek().type === 'op' && (this.peek().value === '+' || this.peek().value === '-')) {
        const op = this.take().value;
        left = {kind: 'bin', op, left, right: this.parseMul()};
      }
      return left;
    }
    parseMul() {
      let left = this.parseUnary();
      while (this.peek().type === 'op' && ['*', '/', '//', '%'].includes(this.peek().value)) {
        const op = this.take().value;
        left = {kind: 'bin', op, left, right: this.parseUnary()};
      }
      return left;
    }
    parseUnary() {
      if (this.peek().type === 'op' && (this.peek().value === '+' || this.peek().value === '-')) {
        const op = this.take().value;
        const operand = this.parseUnary();
        return op === '-' ? {kind: 'un', left: operand} : operand;
      }
      return this.parsePower();
    }
    parsePower() {
      const base = this.parsePostfix();
      if (this.peek().type === 'op' && (this.peek().value === '^' || this.peek().value === '**')) {
        this.take();
        return {kind: 'bin', op: '^', left: base, right: this.parseUnary()};
      }
      return base;
    }
    parsePostfix() {
      let node = this.parsePrimary();
      while (this.peek().type === 'op' && this.peek().value === '!') {
        this.take();
        node = {kind: 'call', func: 'factorial', args: [node]};
      }
      return node;
    }
    parsePrimary() {
      const token = this.take();
      if (token.type === 'num') {
        const value = parseFloat(token.value);
        if (!Number.isFinite(value)) throw new ParseError('bad number');
        return {kind: 'num', value, raw: token.value};
      }
      if (token.type === 'name') {
        const name = token.value;
        if (this.peek().type === 'op' && this.peek().value === '(') {
          if (!has(MATH_FUNCS, name)) throw new ParseError('unknown function');
          this.take();
          const args = [];
          if (!(this.peek().type === 'op' && this.peek().value === ')')) {
            do { args.push(this.parseAdd()); } while (this.match(','));
          }
          if (!this.match(')')) throw new ParseError('missing parenthesis');
          const info = MATH_FUNCS[name];
          if (args.length < info[1] || args.length > info[2]) throw new ParseError('wrong number of values');
          return {kind: 'call', func: name, args};
        }
        if (has(MATH_CONSTANTS, name)) return {kind: 'name', name};
        if (this.allowVariables && /^[a-z]$/.test(name)) return {kind: 'name', name};
        throw new ParseError('unknown name');
      }
      if (token.type === 'op' && token.value === '(') {
        const node = this.parseAdd();
        if (!this.match(')')) throw new ParseError('missing parenthesis');
        return node;
      }
      throw new ParseError('unexpected token');
    }
  }

  /* ---------- Fractions and equations ---------- */

  const bigAbs = value => value < 0n ? -value : value;
  function gcdBig(a, b) {
    a = bigAbs(a);
    b = bigAbs(b);
    while (b) { const temp = a % b; a = b; b = temp; }
    return a || 1n;
  }

  class Frac {
    constructor(numerator, denominator = 1n) {
      let n = BigInt(numerator);
      let d = BigInt(denominator);
      if (d === 0n) throw new CalcError('Division by zero is undefined.');
      if (d < 0n) { n = -n; d = -d; }
      const g = gcdBig(n, d);
      this.n = n / g;
      this.d = d / g;
    }
    add(other) { return new Frac(this.n * other.d + other.n * this.d, this.d * other.d); }
    sub(other) { return new Frac(this.n * other.d - other.n * this.d, this.d * other.d); }
    mul(other) { return new Frac(this.n * other.n, this.d * other.d); }
    div(other) {
      if (other.n === 0n) throw new CalcError('Division by zero is undefined.');
      return new Frac(this.n * other.d, this.d * other.n);
    }
    neg() { return new Frac(-this.n, this.d); }
    isZero() { return this.n === 0n; }
    isOne() { return this.n === 1n && this.d === 1n; }
    isNegative() { return this.n < 0n; }
    compare(other) {
      const left = this.n * other.d;
      const right = other.n * this.d;
      return left < right ? -1 : left > right ? 1 : 0;
    }
    toNumber() { return Number(this.n) / Number(this.d); }
  }

  function fracFromString(raw) {
    const text = String(raw).trim();
    if (/^-?\d+$/.test(text)) return new Frac(BigInt(text));
    const match = /^(-?)(\d+)(?:\.(\d+))?(?:e([+-]?\d+))?$/i.exec(text);
    if (!match) throw new CalcError('Unsupported number.');
    const sign = match[1] === '-' ? -1n : 1n;
    const decimals = match[3] || '';
    let n = BigInt(match[2] + decimals);
    let d = 10n ** BigInt(decimals.length);
    const exponent = match[4] ? Number(match[4]) : 0;
    if (exponent > 0) n *= 10n ** BigInt(exponent);
    else if (exponent < 0) d *= 10n ** BigInt(-exponent);
    return new Frac(sign * n, d);
  }

  function bigSqrt(value) {
    if (value < 0n) return null;
    if (value < 2n) return value;
    let x0 = value / 2n;
    let x1 = (x0 + value / x0) / 2n;
    while (x1 < x0) { x0 = x1; x1 = (x0 + value / x0) / 2n; }
    return x0;
  }

  const formatFraction = value => value.d === 1n ? value.n.toString() : value.n.toString() + '/' + value.d.toString();
  const imaginaryText = value => value.isOne() ? 'i' : formatFraction(value) + 'i';

  const trimPoly = poly => {
    const result = poly.slice();
    while (result.length > 1 && result[result.length - 1].isZero()) result.pop();
    return result;
  };
  const polyAdd = (left, right) => {
    const size = Math.max(left.length, right.length);
    const zero = new Frac(0n);
    const result = [];
    for (let i = 0; i < size; i++) {
      result.push((i < left.length ? left[i] : zero).add(i < right.length ? right[i] : zero));
    }
    return trimPoly(result);
  };
  const polySub = (left, right) => polyAdd(left, right.map(item => item.neg()));
  const polyMul = (left, right) => {
    const result = Array.from({length: left.length + right.length - 1}, () => new Frac(0n));
    for (let i = 0; i < left.length; i++) {
      for (let j = 0; j < right.length; j++) result[i + j] = result[i + j].add(left[i].mul(right[j]));
    }
    const trimmed = trimPoly(result);
    if (trimmed.length > 3) throw new CalcError('Only linear and quadratic equations are supported.');
    return trimmed;
  };

  function formatPoly(poly, variable) {
    const terms = [];
    for (let degree = poly.length - 1; degree >= 0; degree--) {
      const coeff = poly[degree];
      if (coeff.isZero()) continue;
      const sign = coeff.isNegative() ? '-' : '+';
      const amount = coeff.isNegative() ? coeff.neg() : coeff;
      const value = formatFraction(amount);
      let body;
      if (degree === 0) body = value;
      else {
        const coeffText = amount.isOne() ? '' : (amount.d !== 1n ? '(' + value + ')' : value);
        body = coeffText + (degree === 1 ? variable : variable + '^2');
      }
      terms.push([sign, body]);
    }
    if (!terms.length) return '0';
    let result = (terms[0][0] === '-' ? '-' : '') + terms[0][1];
    for (let i = 1; i < terms.length; i++) result += ' ' + terms[i][0] + ' ' + terms[i][1];
    return result;
  }

  function sqrtFraction(value) {
    if (value.isNegative()) return null;
    const top = bigSqrt(value.n);
    const bottom = bigSqrt(value.d);
    if (top !== null && bottom !== null && top * top === value.n && bottom * bottom === value.d) {
      return new Frac(top, bottom);
    }
    return null;
  }

  function polyFromAst(node, variables) {
    if (node.kind === 'num') {
      if (typeof node.raw === 'string') return [fracFromString(node.raw)];
      return [fracFromString(String(node.value))];
    }
    if (node.kind === 'name') {
      if (has(MATH_CONSTANTS, node.name)) return [fracFromString(String(MATH_CONSTANTS[node.name]))];
      if (node.name.length === 1) {
        variables.add(node.name);
        return [new Frac(0n), new Frac(1n)];
      }
      throw new CalcError("Unknown name '" + node.name + "'.");
    }
    if (node.kind === 'un') {
      const operand = polyFromAst(node.left, variables);
      return operand.map(item => item.neg());
    }
    if (node.kind === 'bin') {
      const left = polyFromAst(node.left, variables);
      const right = polyFromAst(node.right, variables);
      if (node.op === '+') return polyAdd(left, right);
      if (node.op === '-') return polySub(left, right);
      if (node.op === '*') return polyMul(left, right);
      if (node.op === '/') {
        if (right.length !== 1) throw new CalcError('The variable cannot be in a denominator.');
        if (right[0].isZero()) throw new CalcError('Division by zero is undefined.');
        return left.map(item => item.div(right[0]));
      }
      if (node.op === '^') {
        if (right.length !== 1 || right[0].d !== 1n || right[0].isNegative()) {
          throw new CalcError('Only whole-number powers 0, 1, and 2 are supported in equations.');
        }
        const exponent = Number(right[0].n);
        if (exponent > 2) throw new CalcError('Only linear and quadratic equations are supported.');
        if (exponent === 0) return [new Frac(1n)];
        if (exponent === 1) return left;
        return polyMul(left, left);
      }
      throw new CalcError('Only +, -, *, /, and powers up to 2 are supported in equations.');
    }
    if (node.kind === 'call') {
      if (!has(MATH_FUNCS, node.func)) {
        throw new CalcError("Unknown function '" + node.func + "'. Try sqrt, sin, log, or another supported function.");
      }
      const values = [];
      for (const arg of node.args) {
        const poly = polyFromAst(arg, variables);
        if (poly.length !== 1) throw new CalcError('Functions of the variable are not supported in equations.');
        values.push(poly[0].toNumber());
      }
      const info = MATH_FUNCS[node.func];
      if (values.length < info[1] || values.length > info[2]) throw new CalcError(node.func + ' gets the wrong number of values.');
      const result = info[0](...values);
      if (typeof result !== 'number' || !Number.isFinite(result)) throw new CalcError('This expression has no real value.');
      return [Number.isInteger(result) ? new Frac(BigInt(result)) : fracFromString(String(result))];
    }
    throw new CalcError('This math expression has a syntax error. Check the operators, parentheses, and numbers.');
  }

  function solveEquation(prepared, original) {
    if ((prepared.match(/=/g) || []).length !== 1) return calcError('Use exactly one equals sign in an equation.', []);
    const parts = prepared.split('=');
    const leftText = parts[0].trim();
    const rightText = parts[1].trim();
    if (!leftText || !rightText) return calcError('Both sides of the equation need a value.', []);
    const variables = new Set();
    let leftPoly;
    let rightPoly;
    try {
      leftPoly = polyFromAst(new Parser(tokenize(leftText), true).parse(), variables);
      rightPoly = polyFromAst(new Parser(tokenize(rightText), true).parse(), variables);
    } catch (error) {
      if (error instanceof ParseError) return calcError(mathErrorMessage(original), []);
      return calcError(error.message || 'This equation cannot be solved.', []);
    }
    if (variables.size > 1) {
      return calcError('Use only one variable in an equation. Found: ' + Array.from(variables).sort().join(', ') + '.', []);
    }
    const variable = variables.size ? Array.from(variables)[0] : 'x';
    const poly = polySub(leftPoly, rightPoly);
    if (poly.length > 3) return calcError('Only linear and quadratic equations are supported.', []);
    const steps = [{op: 'Move all terms to the left and simplify', after: formatPoly(poly, variable) + ' = 0'}];
    const degree = poly.length - 1;
    if (degree === 0) {
      if (poly[0].isZero()) {
        return {text: 'The equation is true for every real number.', steps, citations: [], kind: 'calculation', label: 'Step-by-step equation solver', note: 'Every value of the variable makes both sides equal.'};
      }
      return {text: 'The equation has no solution.', steps, citations: [], kind: 'calculation', label: 'Step-by-step equation solver', note: 'The two sides cannot be equal for any value of the variable.'};
    }
    if (degree === 1) {
      const coeff = poly[1];
      const constant = poly[0];
      if (!constant.isZero()) {
        const move = constant.isNegative()
          ? 'Add ' + formatFraction(constant.neg()) + ' to both sides'
          : 'Subtract ' + formatFraction(constant) + ' from both sides';
        steps.push({op: move, after: formatPoly([new Frac(0n), coeff], variable) + ' = ' + formatFraction(constant.neg())});
      }
      const root = constant.neg().div(coeff);
      if (!coeff.isOne()) steps.push({op: 'Divide both sides by ' + formatFraction(coeff), after: variable + ' = ' + formatFraction(root)});
      return {text: 'The solution is ' + variable + ' = ' + formatFraction(root) + '.', steps, citations: [], kind: 'calculation', label: 'Step-by-step equation solver', note: 'Check the solution by putting it back into the original equation.'};
    }

    const a = poly[2];
    const b = poly[1];
    const c = poly[0];
    steps.push({op: 'Identify the coefficients', after: 'a = ' + formatFraction(a) + ', b = ' + formatFraction(b) + ', c = ' + formatFraction(c)});
    const bSquared = b.mul(b);
    const fourAc = new Frac(4n).mul(a).mul(c);
    const discriminant = bSquared.sub(fourAc);
    const bTerm = b.isNegative() ? '(' + formatFraction(b) + ')^2' : formatFraction(b) + '^2';
    const discriminantOp = 'D = b^2 - 4ac = ' + bTerm + ' - 4(' + formatFraction(a) + ')(' + formatFraction(c) + ') = ' +
      formatFraction(bSquared) + ' - (' + formatFraction(fourAc) + ') = ' + formatFraction(discriminant);
    let discAfter;
    if (discriminant.n > 0n) discAfter = 'D = ' + formatFraction(discriminant) + ' > 0, so there are two real solutions';
    else if (discriminant.isZero()) discAfter = 'D = 0, so there is one repeated real solution';
    else discAfter = 'D = ' + formatFraction(discriminant) + ' < 0, so there are no real solutions';
    steps.push({op: discriminantOp, after: discAfter});
    const negB = b.neg();
    const denominator = new Frac(2n).mul(a);
    const formulaOp = variable + ' = (-b ± sqrt(D)) / (2a) = (' + formatFraction(negB) + ' ± sqrt(' +
      formatFraction(discriminant) + ')) / ' + formatFraction(denominator);

    if (discriminant.isNegative()) {
      const absDisc = discriminant.neg();
      const sqrtDisc = sqrtFraction(absDisc);
      const real = negB.div(denominator);
      let imagText;
      if (sqrtDisc !== null) {
        const imag = sqrtDisc.div(new Frac(2n).mul(a.isNegative() ? a.neg() : a));
        imagText = imaginaryText(imag);
      } else {
        const imag = Math.sqrt(absDisc.toNumber()) / (2 * Math.abs(a.toNumber()));
        imagText = Math.abs(imag - 1) < 1e-12 ? 'i' : formatNumber(imag) + 'i';
      }
      const realText = formatFraction(real);
      const first = real.isZero() ? imagText : realText + ' + ' + imagText;
      const second = real.isZero() ? '-' + imagText : realText + ' - ' + imagText;
      steps.push({op: formulaOp, after: 'D < 0, so sqrt(' + formatFraction(discriminant) + ') = ' + imagText + ' and the roots use i'});
      steps.push({op: 'Write the two complex solutions', after: variable + ' = ' + first + ' and ' + variable + ' = ' + second});
      return {text: 'The equation has two complex solutions: ' + variable + ' = ' + first + ' and ' + variable + ' = ' + second + '.', steps, citations: [], kind: 'calculation', label: 'Step-by-step equation solver', note: 'D is negative, so the graph does not cross the real axis. The solutions use i = sqrt(-1).'};
    }

    const sqrtDisc = sqrtFraction(discriminant);
    if (discriminant.isZero()) {
      const root = negB.div(denominator);
      steps.push({op: formulaOp, after: variable + ' = ' + formatFraction(negB) + ' / ' + formatFraction(denominator)});
      steps.push({op: 'Simplify the fraction', after: variable + ' = ' + formatFraction(root)});
      return {text: 'The equation has one repeated real solution: ' + variable + ' = ' + formatFraction(root) + '.', steps, citations: [], kind: 'calculation', label: 'Step-by-step equation solver', note: 'The discriminant is zero, so the two roots are the same.'};
    }
    if (sqrtDisc !== null) {
      const roots = [negB.add(sqrtDisc).div(denominator), negB.sub(sqrtDisc).div(denominator)];
      steps.push({op: formulaOp, after: variable + ' = (' + formatFraction(negB) + ' ± ' + formatFraction(sqrtDisc) + ') / ' + formatFraction(denominator)});
      const ordered = roots.slice().sort((first, second) => first.compare(second));
      const signs = ordered.map(root => root.compare(roots[0]) === 0 ? '+' : '-');
      ordered.forEach((root, index) => {
        steps.push({op: 'Solution ' + (index + 1) + ': (' + formatFraction(negB) + ' ' + signs[index] + ' ' + formatFraction(sqrtDisc) + ') / ' + formatFraction(denominator), after: variable + ' = ' + formatFraction(root)});
      });
      const answer = 'The solutions are ' + variable + ' = ' + formatFraction(ordered[0]) + ' and ' + variable + ' = ' + formatFraction(ordered[1]) + '.';
      return {text: answer, steps, citations: [], kind: 'calculation', label: 'Step-by-step equation solver', note: 'The discriminant is a perfect square, so both solutions are exact fractions.'};
    }
    const rootValue = Math.sqrt(discriminant.toNumber());
    const roots = [(-b.toNumber() + rootValue) / (2 * a.toNumber()), (-b.toNumber() - rootValue) / (2 * a.toNumber())];
    const ordered = roots.slice().sort((first, second) => first - second);
    steps.push({op: formulaOp, after: variable + ' = (' + formatFraction(negB) + ' ± ' + formatNumber(rootValue) + ') / ' + formatFraction(denominator) + '  (sqrt is approximate)'});
    steps.push({op: 'Solution 1', after: variable + ' ≈ ' + formatNumber(ordered[0])});
    steps.push({op: 'Solution 2', after: variable + ' ≈ ' + formatNumber(ordered[1])});
    return {text: 'The solutions are approximately ' + variable + ' = ' + formatNumber(ordered[0]) + ' and ' + variable + ' = ' + formatNumber(ordered[1]) + '.', steps, citations: [], kind: 'calculation', label: 'Step-by-step equation solver', note: 'The discriminant is not a perfect square, so the decimal answers are rounded.'};
  }

  function calculatorFallback(query) {
    let raw = stripMathPrefix(query).replace(/\?+$/, '').trim();
    if (!raw || raw.length > 200) return null;
    if (!looksLikeMath(raw)) return null;
    const original = raw.toLowerCase();
    if (raw.includes('=')) {
      const prepared = prepareMathText(original, true);
      return solveEquation(prepared, original);
    }
    let text = raw;
    if ((raw.match(/=/g) || []).length === 1 && raw.endsWith('=')) text = raw.replace(/[= ]+$/g, '').trim();
    const singleVariables = (text.toLowerCase().match(/[a-z]+/g) || []).filter(word => word.length === 1 && !has(MATH_CONSTANTS, word));
    if (singleVariables.length) {
      return calcError('This has a variable. Add an equals sign and a value to make an equation, such as x + 2 = 5.', [],
        'For example: 2x + 3 = 7, or x^2 - 5x + 6 = 0.');
    }
    let prepared = prepareMathText(text.toLowerCase(), false);
    const ofMatch = /^([0-9.]+)\s*(?:%|percent)\s+of\s+([0-9.]+)$/.exec(prepared);
    if (ofMatch) {
      prepared = ofMatch[1] + '/100*' + ofMatch[2];
    } else {
      prepared = prepared.replace(/(\d+(?:\.\d+)?)\s*%(?!\s*\d)/g, '($1/100)');
    }
    if (/\b(and|the|of|world|cup|what|who|weather)\b/.test(prepared)) return null;
    let root;
    try {
      root = new Parser(tokenize(prepared), false).parse();
    } catch (error) {
      return calcError(mathErrorMessage(original), []);
    }
    const solver = new MathSolver(root);
    try {
      const value = solver.solve();
      if (Math.abs(value) >= 1e100) return calcError('The result is too large to show.', solver.steps);
      const shown = formatNumber(value);
      return {text: 'The result is ' + shown + '.', steps: solver.steps, citations: [], kind: 'calculation', label: 'Step-by-step math solver', note: 'Solved in your browser in order of operations.'};
    } catch (error) {
      let message = error && error.message ? error.message : '';
      if (message.includes('math domain error')) message = 'This expression has no real value.';
      else if (!message || message.length > 90) message = 'This expression cannot be evaluated.';
      return calcError(message, solver.steps);
    }
  }

  /* ---------- Search orchestration ---------- */

  function staticResult(query, limit, dictionary, prism, weather, reddit, movie, currency, time, stock, errors) {
    let answer = null;
    let answerSource = null;
    if (weather.answer) {
      answer = weather.answer;
      answerSource = 'Live weather';
    } else if (movie && movie.answer) {
      answer = movie.answer;
      answerSource = 'Movie info';
    } else if (currency && currency.answer) {
      answer = currency.answer;
      answerSource = 'Currency conversion';
    } else if (time && time.answer) {
      answer = time.answer;
      answerSource = 'Time zone';
    } else if (stock && stock.answer) {
      answer = stock.answer;
      answerSource = stock.answer.label || 'Stock lookup';
    } else if (dictionary.answer) {
      answer = dictionary.answer;
      answerSource = 'Dictionary';
    } else if (prism.answer) {
      answer = prism.answer;
      answerSource = 'Prism';
    } else {
      answer = extractiveAnswer((prism.docs || []).slice(0, 5), query);
      if (answer) answerSource = 'Top passages';
    }

    const docs = [];
    const seen = new Set();
    let lists = [];
    if (weather.answer) lists = [weather.docs || [], (reddit && reddit.docs) || []];
    else if (movie && movie.answer) lists = [(movie.docs || []), (reddit && reddit.docs) || []];
    else lists = [prism.docs || [], weather.docs || [], (reddit && reddit.docs) || []];
    for (const list of lists) {
      for (const doc of list) {
        if (!doc || !doc.url || seen.has(doc.url)) continue;
        seen.add(doc.url);
        docs.push(doc);
      }
    }
    const results = docs.slice(0, limit);
    if (!results.length && !(answer && answer.kind === 'dictionary') && !(answer && answer.kind === 'weather') && !(answer && answer.kind === 'movie') && !(answer && answer.kind === 'currency') && !(answer && answer.kind === 'time') && !(answer && answer.kind === 'stock') && !(answer && answer.kind === 'conversion')) {
      answer = null;
      answerSource = null;
    }
    return {
      query, total: results.length, results, answer, answer_source: answerSource,
      suggestion: (weather.answer || (movie && movie.answer) || dictionary.answer) ? null : (prism.suggestion || null),
      providers: [], errors, took_ms: (weather.answer || (movie && movie.answer) || dictionary.answer) ? 0 : (prism.took_ms || 0)
    };
  }

  async function overviewFallback(query, docs) {
    const clean = String(query || '').trim().slice(0, 400);
    if (!clean || typeof fetch !== 'function') return null;
    const sources = [];
    const seen = new Set();
    for (const doc of (Array.isArray(docs) ? docs : [])) {
      if (!doc || !doc.url || seen.has(doc.url)) continue;
      if (!/^https?:\/\//i.test(String(doc.url))) continue;
      seen.add(doc.url);
      const text = String(doc.text || doc.snippet || doc.description || '').trim().slice(0, 1200);
      sources.push({
        title: String(doc.title || '').trim().slice(0, 240),
        url: String(doc.url).slice(0, 500),
        domain: String(doc.domain || '').slice(0, 120),
        text,
      });
      if (sources.length >= 8) break;
    }
    try {
      const options = {
        method: 'POST',
        headers: {'Content-Type': 'application/json', 'Accept': 'application/json'},
        body: JSON.stringify({query: clean, sources}),
      };
      if (typeof AbortSignal !== 'undefined' && AbortSignal.timeout) options.signal = AbortSignal.timeout(30000);
      const response = await fetch(OVERVIEW_URL, options);
      if (!response.ok) return null;
      const payload = await response.json();
      const overview = payload && payload.overview;
      return overview && overview.summary ? overview : null;
    } catch {
      return null;
    }
  }

  function attachStaticOverview(result, overview) {
    if (!overview || !overview.summary) return result;
    if (result.answer && result.answer.kind !== 'ai_overview') {
      result.secondary_answer = result.answer;
      result.secondary_answer_source = result.answer_source;
    }
    result.ai_overview = overview;
    if (overview.answer) {
      result.answer = overview.answer;
      result.answer_source = 'AI Overview';
    }
    result.providers = [...(result.providers || []),
      {name: 'AI Overview', status: 'ok', count: (overview.sources || []).length}];
    return result;
  }

  async function prismStaticSearch(rawQuery, rawLimit = 20, rawLang = 'auto', onPartial = null) {
    const query = String(rawQuery || '').trim();
    const limit = Math.max(1, Math.min(parseInt(rawLimit, 10) || 20, 100));
    if (!query) {
      return {query, total: 0, results: [], answer: null, answer_source: null, providers: [], errors: []};
    }

    let calculation = null;
    try { calculation = calculatorFallback(query); } catch (error) { calculation = null; }
    if (calculation) {
      try {
        const overview = await overviewFallback(query, []);
        return attachStaticOverview({query, total: 0, results: [], answer: calculation, answer_source: 'Local calculator', providers: [{name: 'Local calculator', status: 'ok', count: 1}], errors: []}, overview);
      } catch {
        return {query, total: 0, results: [], answer: calculation, answer_source: 'Local calculator', providers: [{name: 'Local calculator', status: 'ok', count: 1}], errors: [], ai_overview: null};
      }
    }

    const prismQuery = dictionaryWord(query) || query;
    if (privacyShieldOn()) {
      const prism = await prismFallback(prismQuery, limit)
        .catch(error => ({docs: [], answer: null, called: true, error: String(error && error.message || error).slice(0, 180)}));
      const errors = prism.error ? [{provider: 'Prism', message: prism.error}] : [];
      const empty = {docs: [], answer: null, called: false};
      const result = staticResult(query, limit, empty, prism, empty, {docs: [], called: false},
        empty, empty, empty, empty, errors);
      result.private = true;
      try {
        const overview = await overviewFallback(query, result.results || []);
        return attachStaticOverview(result, overview);
      } catch {
        return result;
      }
    }
    let dictionaryDone = false;
    const dictionaryPromise = dictionaryFallback(query, rawLang)
      .then(value => { dictionaryDone = true; return value; })
      .catch(error => {
        dictionaryDone = true;
        return {docs: [], answer: null, called: true, error: String(error && error.message || error).slice(0, 180)};
      });
    const prismPromise = prismFallback(prismQuery, limit)
      .catch(error => ({docs: [], answer: null, called: true, error: String(error && error.message || error).slice(0, 180)}));
    const weatherPromise = weatherFallback(query)
      .catch(error => ({docs: [], answer: null, called: true, error: String(error && error.message || error).slice(0, 180)}));
    const moviePromise = movieFallback(query)
      .catch(error => ({docs: [], answer: null, called: true, error: String(error && error.message || error).slice(0, 180)}));
    const currencyPromise = currencyFallback(query)
      .catch(error => ({docs: [], answer: null, called: true, error: String(error && error.message || error).slice(0, 180)}));
    const timePromise = Promise.resolve().then(() => timeZoneFallback(query))
      .catch(error => ({docs: [], answer: null, called: true, error: String(error && error.message || error).slice(0, 180)}));
    const stockPromise = stockFallback(query)
      .catch(error => ({docs: [], answer: null, called: true, error: String(error && error.message || error).slice(0, 180)}));
    const redditPromise = redditFallback(query, limit)
      .catch(error => ({docs: [], called: true, error: String(error && error.message || error).slice(0, 180)}));
    const wikipediaPromise = wikipediaFallback(query, 5)
      .catch(() => ({docs: [], called: true}));

    const [prism, weather, movie, currency, time, stock, reddit, wikipedia] = await Promise.all([prismPromise, weatherPromise, moviePromise, currencyPromise, timePromise, stockPromise, redditPromise, wikipediaPromise]);
    if (!prism.error && wikipedia.docs && wikipedia.docs.length) {
      prism.docs = [...(prism.docs || []), ...wikipedia.docs];
    }
    const prismErrors = prism.error ? [{provider: 'Prism', message: prism.error}] : [];
    const weatherErrors = weather.error ? [{provider: 'wttr.in', message: weather.error}] : [];
    const movieErrors = movie.error ? [{provider: 'TMDB', message: movie.error}] : [];
    const redditErrors = reddit.error ? [{provider: 'Reddit', message: reddit.error}] : [];
    if (typeof onPartial === 'function' && !dictionaryDone && ((prism.docs && prism.docs.length) || weather.answer || (movie && movie.answer) || (reddit.docs && reddit.docs.length))) {
      try {
        onPartial(staticResult(query, limit, {docs: [], answer: null, called: false}, prism, weather, reddit, movie, currency, time, stock, [...prismErrors, ...weatherErrors, ...movieErrors, ...redditErrors]));
      } catch {}
    }
    const dictionary = await dictionaryPromise;
    const errors = [];
    if (dictionary.error) errors.push({provider: 'Dictionary', message: dictionary.error});
    errors.push(...prismErrors, ...weatherErrors, ...movieErrors, ...redditErrors);
    const result = staticResult(query, limit, dictionary, prism, weather, reddit, movie, currency, time, stock, errors);
    try {
      const overview = await overviewFallback(query, result.results || prism.docs || []);
      return attachStaticOverview(result, overview);
    } catch {
      return result;
    }
  }

  async function prismStaticSuggest(rawQuery, rawLimit = 8) {
    const query = String(rawQuery || '').trim().toLowerCase();
    const limit = Math.max(1, Math.min(parseInt(rawLimit, 10) || 8, 20));
    if (query.length < 2) return [];
    const match = /([a-z0-9]*)$/.exec(query);
    if (!match) return [];
    const prefix = match[1];
    const base = query.slice(0, match.index).trim();
    if (prefix.length < 4) return [];
    const index = await loadPrismIndex();
    const data = prismSpellingData(index);
    const found = [];
    for (const [word, count] of data.counts) {
      if (word.startsWith(prefix)) found.push([count, word]);
    }
    if (!found.length) {
      if (!base && prefix.length >= 3) {
        const fixed = prismCorrectWord(prefix, data.counts, data.trie);
        if (fixed !== prefix) return [fixed];
      }
      return [];
    }
    found.sort((a, b) => b[0] - a[0] || (a[1] < b[1] ? -1 : 1));
    const suggestions = [];
    for (const [, word] of found) {
      const suggestion = (base ? base + ' ' : '') + word;
      if (!suggestions.includes(suggestion)) suggestions.push(suggestion);
      if (suggestions.length >= limit) break;
    }
    return suggestions;
  }

  async function prismStaticHasResults(rawQuery) {
    const query = String(rawQuery || '').trim();
    if (!query) return false;
    try {
      const index = await loadPrismIndex();
      const synonyms = await prismLoadSynonyms();
      const prismQuery = dictionaryWord(query) || query;
      if (searchPrismIndex(index, prismQuery, 1, synonyms).length) return true;
      const suggestion = prismSuggest(index, query);
      if (suggestion && suggestion.toLowerCase() !== prismQuery.toLowerCase()) {
        return searchPrismIndex(index, suggestion, 1, synonyms).length > 0;
      }
      return false;
    } catch {
      return false;
    }
  }

  window.prismStaticSearch = prismStaticSearch;
  window.prismStaticSuggest = prismStaticSuggest;
  window.prismStaticHasResults = prismStaticHasResults;
  if (typeof location === 'undefined' || location.protocol === 'file:' || /(^|\.)github\.io$/i.test(location.hostname)) {
    loadPrismIndex().then(index => {
      const prepare = () => {
        try { prismSpellingData(index); } catch {}
      };
      if (typeof requestIdleCallback === 'function') requestIdleCallback(prepare, {timeout: 1200});
      else setTimeout(prepare, 50);
    }).catch(() => {});
  }
})();
