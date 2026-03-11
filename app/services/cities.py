import gzip
import json
from pathlib import Path

_cities_cache = None


def _load_cities():
  global _cities_cache
  if _cities_cache is not None:
    return _cities_cache

  cities_path = Path(__file__).resolve().parent.parent / 'data' / 'cities.json.gz'
  try:
    with gzip.open(cities_path, 'rt', encoding='utf-8') as fh:
      raw = json.load(fh)
  except Exception:
    _cities_cache = []
    return _cities_cache

  seen = set()
  cities = []
  for city in raw:
    name = str(city.get('name') or '').strip()
    state = str(city.get('state_name') or '').strip()
    country = str(city.get('country_name') or '').strip()
    country_code = str(city.get('country_code') or '').strip()
    if not name or not country:
      continue

    key = f"{name.lower()}|{country.lower()}|{state.lower()}"
    if key in seen:
      continue
    seen.add(key)

    parts = [name]
    if state:
      parts.append(state)
    parts.append(country)

    label = ', '.join(parts)
    cities.append(
      {
        'city': name,
        'state': state,
        'country': country,
        'label': label,
        'nameLower': name.lower(),
        'valueLower': label.lower(),
        'searchText': f"{name} {state} {country} {country_code}".lower(),
      }
    )

  cities.sort(key=lambda x: x['label'])
  _cities_cache = cities
  return _cities_cache


def search_cities(query: str | None, limit: int = 20) -> list[dict]:
  q = str(query or '').strip().lower()
  if len(q) < 2:
    return []

  max_items = min(max(int(limit or 20), 1), 50)
  cities = _load_cities()

  exact = []
  prefix = []
  token_prefix = []
  includes = []

  for city in cities:
    if city['nameLower'] == q:
      exact.append(city)
      if len(exact) >= max_items:
        break
      continue

    # Match only against city name, not state/country.
    if city['nameLower'].startswith(q):
      prefix.append(city)
      if len(exact) + len(prefix) >= max_items:
        break
      continue

    if f' {q}' in city['nameLower']:
      token_prefix.append(city)
      if len(exact) + len(prefix) + len(token_prefix) >= max_items:
        break
      continue

    if q in city['nameLower']:
      name_index = city['nameLower'].find(q)
      score = name_index if name_index >= 0 else 1000
      includes.append((score, city))

  includes.sort(key=lambda x: (x[0], x[1]['label']))
  merged = exact + prefix + token_prefix + [item for _, item in includes]

  return [
    {
      'city': item['city'],
      'state': item['state'],
      'country': item['country'],
      'label': item['label'],
    }
    for item in merged[:max_items]
  ]
