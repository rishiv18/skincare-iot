"""Local copy of Open Beauty Facts for closest-match lookup of label text.

Open Beauty Facts' own search needs every keyword to match, so one misread or missing word on a label
returns nothing. Instead the whole catalogue (~55k named products, a 21 MB daily export) is kept on the
laptop and matched fuzzily:

1. Brand: the label's words and word pairs are compared with every known brand (typo-tolerant), and the
   brand found on the biggest text wins.
2. Candidates: that brand's products, or, if no brand was found, the closest few hundred products overall.
3. Score: each word of a product name earns its best similarity to any word on the label (so "Moisturisng"
   still counts for "Moisturising"), plus how much of the label's big text the product name covers, plus a
   bonus for the brand. Missing or extra words lower the score a little instead of failing the search.

Refresh: scripts/update_catalogue.py (run_server.ps1 runs it when the copy is over 7 days old).
"""
import csv
import gzip
import json
import re
import unicodedata
from functools import lru_cache
from pathlib import Path

from rapidfuzz import fuzz, process

from app.config import REPO

DATA = REPO / 'data'
EXPORT_URL = 'https://static.openbeautyfacts.org/data/en.openbeautyfacts.org.products.csv.gz'
EXPORT = DATA / 'obf_products.csv.gz'
INDEX = DATA / 'obf_index.json.gz'

# Words on most labels that say nothing about which product it is.
NOISE = {'the', 'and', 'for', 'with', 'skin', 'all', 'types', 'type', 'face', 'facial', 'ml', 'fl', 'oz', 'new', 'dry',
         'normal', 'very', 'to', 'of', 'de', 'la', 'le', 'et', 'pour', 'peau', 'peaux', 'en', 'du', 'des', 'et', 'g',
         'dermatologist', 'developed', 'tested', 'recommended', 'free', 'fragrance', 'paraben', 'non', 'comedogenic',
         'with', 'by', 'in', 'on', 'a', 'an', 'is', 'from', 'sensitive', 'oily', 'combination'}
WORD_MATCH = 72        # word similarity (0-100) below this counts as not on the label


def norm(text: str) -> str:
    text = unicodedata.normalize('NFKD', text or '').encode('ascii', 'ignore').decode()
    return re.sub(r'[^a-z0-9%+]+', ' ', text.lower()).strip()


def tokens(text: str) -> list[str]:
    return [w for w in norm(text).split() if len(w) >= 2 and w not in NOISE]


# ---------- building the index from the export ----------

def build_index(export: Path = EXPORT, out: Path = INDEX) -> int:
    """Keep only what matching needs: [barcode, brand, name, size, image]. Returns the product count."""
    csv.field_size_limit(10 ** 8)
    rows = []
    with gzip.open(export, 'rt', encoding='utf-8', newline='') as f:
        for r in csv.DictReader(f, delimiter='\t'):
            name = (r.get('product_name') or r.get('generic_name') or '').strip()
            code = (r.get('code') or '').strip()
            if not name or not code.isdigit():
                continue
            brand = (r.get('brands_en') or r.get('brands') or '').split(',')[0].strip()
            if not brand and r.get('brands_tags'):
                brand = r['brands_tags'].split(',')[0].split(':')[-1].replace('-', ' ').title()
            rows.append([code, brand, name, (r.get('quantity') or '').strip() or None,
                         (r.get('image_small_url') or '').strip() or None])
    with gzip.open(out, 'wt', encoding='utf-8') as f:
        json.dump(rows, f, separators=(',', ':'))
    load.cache_clear()
    return len(rows)


# ---------- matching ----------

class Index:
    def __init__(self, rows):
        self.rows = rows
        self.keys = [norm(f'{r[1]} {r[2]}') for r in rows]
        self.by_brand: dict[str, list[int]] = {}
        for i, r in enumerate(rows):
            b = norm(r[1])
            if b:
                self.by_brand.setdefault(b, []).append(i)
        self.brands = list(self.by_brand)

    def brand_guesses(self, grams: set[str], keep: int = 6) -> list[str]:
        """Known brands close to some word or word pair on the label. Several are kept on purpose: the
        catalogue spells brands many ways ("cerave", "cerav", "cera ve") and a misread can land on any."""
        found: dict[str, float] = {}
        for g in grams:
            if len(g) < 3 or g in NOISE:
                continue
            for brand, sim, _ in process.extract(g, self.brands, scorer=fuzz.ratio, score_cutoff=80, limit=4):
                found[brand] = max(found.get(brand, 0), sim + min(len(brand), 12))
        return sorted(found, key=lambda b: -found[b])[:keep]


    def display_brand(self, brand: str) -> str:
        """The spelling of a brand most products use ("The Ordinary", not "the-ordinary")."""
        from collections import Counter
        names = Counter(self.rows[i][1] for i in self.by_brand.get(brand, []))
        tidy = [n for n, _ in names.most_common() if '-' not in n and n != n.lower()]
        return tidy[0] if tidy else (names.most_common(1)[0][0].replace('-', ' ').title() if names else brand.title())


@lru_cache(maxsize=1)
def load() -> Index | None:
    if not INDEX.exists():
        return None
    with gzip.open(INDEX, 'rt', encoding='utf-8') as f:
        return Index(json.load(f))


def _best_word(word: str, label_words: list[str]) -> float:
    if word in label_words:
        return 1.0
    if len(word) <= 2:
        return 0.0
    hit = process.extractOne(word, label_words, scorer=fuzz.ratio, score_cutoff=WORD_MATCH)
    return hit[1] / 100 if hit else 0.0


BULLETS = re.compile(r'\s*[•·|*]\s*')


def parse_label(lines: list[str]) -> dict:
    """Split label text (biggest text first) into brand and product name. Labels don't say which text is
    which, so: the brand is the known brand that best matches the label (whole brand name covered, on big
    text, common in the catalogue); the product name is the biggest line that isn't the brand."""
    import math
    index = load()
    lines = [ln.strip() for ln in lines if ln and ln.strip()]
    all_words = [w for ln in lines for w in norm(ln).split()]
    brand_key, best = None, 0.0
    if index and all_words:
        for rank, line in enumerate(lines[:4]):
            for g in grams_of([line]):
                if len(g) < 3 or g in NOISE:
                    continue
                for b, _, _ in process.extract(g, index.brands, scorer=fuzz.ratio, score_cutoff=80, limit=4):
                    # every word of the brand should be somewhere on the label ("The" + "Ordinary")
                    cover = sum(max(fuzz.ratio(bw, w) for w in all_words) for bw in b.split()) / len(b.split())
                    if cover < 80:
                        continue
                    sc = cover - 8 * rank + 6 * math.log10(len(index.by_brand[b]) + 1)
                    if sc > best:
                        brand_key, best = b, sc
    if brand_key:   # the catalogue has misspelt brands ("cerav"): prefer a near-identical, much bigger brand
        size = len(index.by_brand[brand_key])
        for b, _, _ in process.extract(brand_key, index.brands, scorer=fuzz.ratio, score_cutoff=85, limit=5):
            if len(index.by_brand[b]) >= 2 * max(size, 1) and len(index.by_brand[b]) > len(index.by_brand[brand_key]):
                brand_key = b
    brand_words = brand_key.split() if brand_key else []

    def is_brand_text(line):
        rest = [w for w in norm(line).split()
                if not any(fuzz.ratio(w, bw) >= 80 for bw in brand_words) and w not in NOISE]
        return not rest

    name = ''
    for line in lines[:4]:
        if is_brand_text(line) or not re.search(r'[A-Za-z]{3}', line):
            continue
        name = BULLETS.sub(' + ', line).strip(' .,:;-+')
        break
    return {'brand_key': brand_key, 'brand': index.display_brand(brand_key) if brand_key else '', 'name': name}


def grams_of(lines: list[str]) -> set[str]:
    out = set()
    for line in lines:
        words = norm(line).split()
        out |= {' '.join(words[i:i + n]) for n in (1, 2, 3) for i in range(len(words) - n + 1)}
    return out


def brand_similarity(brand: str, grams: set[str]) -> float:
    b = norm(brand)
    if not b or not grams:
        return 0.0
    hit = process.extractOne(b, list(grams), scorer=fuzz.ratio, score_cutoff=80)
    return hit[1] / 100 if hit else 0.0


def score(brand: str, name: str, label_words: list[str], key_words: list[str], grams: set[str]) -> float:
    """0-1: how well a product (brand + name) matches the label text.
    70 %: its name words found on the label (typo-tolerant) and the label's big words explained by its name,
          half each.
    30 %: its brand found on the label."""
    brand_words = tokens(brand)
    best = 0.0
    for part in name.split(' / '):                 # bilingual names: score the better half
        words = [w for w in tokens(part) if w not in brand_words]
        if not words:
            continue
        covered = sum(_best_word(w, label_words) for w in words) / len(words)
        keys = [k for k in key_words if _best_word(k, brand_words) == 0]   # brand words are scored separately
        explained = (sum(_best_word(k, words) for k in keys) / len(keys)) if keys else covered
        best = max(best, 0.5 * covered + 0.5 * explained)
    return round(min(1.0, 0.7 * best + 0.3 * brand_similarity(brand, grams)), 3)


def match(lines: list[str], key_lines: list[str] | None = None, limit: int = 6, extra: list[dict] = ()) -> list[dict]:
    """Closest products for label text. lines: all text read (biggest first); key_lines: the big text
    (brand and product name), which a good match must explain. extra: candidates from elsewhere
    (the live Open Beauty Facts search), scored the same way."""
    index = load()
    key_lines = key_lines or lines[:3]
    label_words = list(dict.fromkeys(w for line in lines for w in tokens(line)))
    key_words = list(dict.fromkeys(w for line in key_lines for w in tokens(line)))
    if not label_words:
        return []
    grams = grams_of(key_lines + lines)
    candidates: dict[str, dict] = {}
    if index:
        ids = []
        parsed = parse_label(key_lines + lines)['brand_key']
        if parsed:
            ids += index.by_brand[parsed]
        for b in index.brand_guesses(grams_of(key_lines) or grams):
            ids += index.by_brand[b][:2000]
        query = ' '.join(key_words) or ' '.join(label_words)
        ids += [i for _, _, i in process.extract(query, index.keys, scorer=fuzz.token_set_ratio, limit=300)]
        for i in ids:
            code, b, name, size, image = index.rows[i]
            candidates[code] = {'barcode': code, 'brand': b, 'name': name, 'size': size, 'image_url': image}
    for c in extra:
        candidates.setdefault(c['barcode'], c)
    scored = [{**c, 'score': score(c['brand'], c['name'], label_words, key_words, grams)} for c in candidates.values()]
    scored.sort(key=lambda c: (-c['score'], c['image_url'] is None, len(c['name'])))
    out, seen = [], set()
    for c in scored:
        same = (norm(c['brand']), norm(c['name']), norm(c['size'] or ''))
        if c['score'] <= 0.3 or same in seen:
            continue
        seen.add(same)
        out.append(c)
        if len(out) == limit:
            break
    return out
