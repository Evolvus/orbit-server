from datetime import datetime, timedelta, timezone

import jwt
from jwt import InvalidTokenError

from app.core.config import JWT_ALGORITHM, JWT_EXPIRES_HOURS, JWT_SECRET


def create_access_token(user: dict) -> str:
  expires_at = datetime.now(timezone.utc) + timedelta(hours=JWT_EXPIRES_HOURS)
  payload = {
    'sub': user.get('email'),
    'name': user.get('name'),
    'role': user.get('role'),
    'exp': expires_at,
    'iat': datetime.now(timezone.utc),
  }
  return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGORITHM)


def decode_access_token(token: str) -> dict:
  try:
    payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
    return payload
  except InvalidTokenError as exc:
    raise ValueError('invalid_token') from exc
