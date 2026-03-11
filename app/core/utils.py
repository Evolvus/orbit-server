from datetime import datetime, timezone


def now_iso() -> str:
  return datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z')


def normalize_email(value: str | None) -> str:
  return str(value or '').strip().lower()


def normalize_item(value: str | None) -> str:
  return str(value or '').strip()


def strip_mongo_id(value):
  if isinstance(value, dict):
    return {k: strip_mongo_id(v) for k, v in value.items() if k != '_id'}
  if isinstance(value, list):
    return [strip_mongo_id(v) for v in value]
  return value
