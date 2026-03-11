from datetime import datetime
from email.message import EmailMessage
import mimetypes
import io
from pathlib import Path
import re
import smtplib
import ssl
import urllib.parse
import urllib.request
import uuid
import json as jsonlib

import boto3
from fastapi import FastAPI, HTTPException, Body, Path as FPath, Query, Response, status, Request, UploadFile, File, Form, BackgroundTasks
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pypdf import PdfReader

from app.core.db import db, next_counter, seed_if_needed
from app.core.config import (
  ALLOW_ANY_DOMAIN,
  ORBIT_PORTAL_BASE_URL,
  SMTP_HOST,
  SMTP_PORT,
  SMTP_USERNAME,
  SMTP_PASSWORD,
  SMTP_FROM_EMAIL,
  SMTP_USE_TLS,
  TEAMS_WEBHOOK_URL,
  S3_ENDPOINT_URL,
  S3_REGION,
  S3_ACCESS_KEY_ID,
  S3_SECRET_ACCESS_KEY,
  S3_BUCKET,
  S3_FORCE_PATH_STYLE,
)
from app.core.utils import normalize_email, normalize_item, now_iso, strip_mongo_id
from app.services.auth import create_access_token, decode_access_token
from app.services.cities import search_cities

app = FastAPI(title='Evolvus Orbit API', version='1.0.0')
UPLOADS_DIR = Path(__file__).resolve().parent.parent / 'uploads'
UPLOADS_DIR.mkdir(parents=True, exist_ok=True)

app.add_middleware(
  CORSMiddleware,
  allow_origins=['*'],
  allow_credentials=True,
  allow_methods=['*'],
  allow_headers=['*'],
)

CONFIG_KEYS = {'expenseTypes', 'travelModes', 'mealPreferences', 'urgencies', 'currencies', 'newsCategories'}
PUBLIC_API_PATHS = {'/api/health', '/api/auth/session'}
SUPER_ADMIN_EMAIL = 'prashant@evolvussolutions.com'
NOTIFICATION_CATEGORIES = ('all', 'travel', 'claims', 'leave', 'news', 'chirps', 'documents')
NOTIFICATION_CHANNELS = ('inApp', 'email', 'teams')

app.mount('/uploads', StaticFiles(directory=str(UPLOADS_DIR)), name='uploads')


@app.on_event('startup')
def on_startup():
  seed_if_needed()


@app.middleware('http')
async def jwt_auth_middleware(request: Request, call_next):
  path = request.url.path
  if path.startswith('/api') and path not in PUBLIC_API_PATHS:
    auth_header = request.headers.get('Authorization', '')
    if not auth_header.startswith('Bearer '):
      return JSONResponse(status_code=401, content={'message': 'Unauthorized'})

    token = auth_header.replace('Bearer ', '', 1).strip()
    if not token:
      return JSONResponse(status_code=401, content={'message': 'Unauthorized'})

    try:
      payload = decode_access_token(token)
      request.state.auth = payload
    except ValueError:
      return JSONResponse(status_code=401, content={'message': 'Unauthorized'})

  return await call_next(request)


def get_settings() -> dict:
  settings = db.settings.find_one({'_singleton': 'settings'})
  return strip_mongo_id(settings or {})


def get_leave_policies(settings: dict) -> list[dict]:
  policies = settings.get('leavePolicies')
  if isinstance(policies, list) and policies:
    normalized = []
    for item in policies:
      if not isinstance(item, dict):
        continue
      leave_type = normalize_item(item.get('type'))
      try:
        annual_quota = int(item.get('annualQuota'))
      except Exception:
        annual_quota = 0
      if leave_type and annual_quota >= 0:
        normalized.append({'type': leave_type, 'annualQuota': annual_quota})
    if normalized:
      return normalized

  legacy_types = settings.get('leaveTypes') or []
  legacy_quota = int(settings.get('annualLeaveQuota') or 0)
  if legacy_types:
    per_type = max(1, legacy_quota // max(1, len(legacy_types))) if legacy_quota else 10
    return [{'type': str(item), 'annualQuota': per_type} for item in legacy_types]
  return []


def get_employees() -> list[dict]:
  employees = list(db.employees.find({}, {'_id': 0}).sort('email', 1))
  return employees


def get_projects() -> list[dict]:
  projects = list(db.projects.find({}, {'_id': 0}).sort('code', 1))
  return projects


def get_employee_by_email(email: str):
  return db.employees.find_one({'email': normalize_email(email)})


def get_project_by_code(code: str):
  return db.projects.find_one({'code': str(code or '').strip().upper()})


def get_notification_channels_config() -> dict:
  settings = get_settings()
  configured = settings.get('notificationChannels') if isinstance(settings.get('notificationChannels'), dict) else {}
  smtp_port_value = configured.get('smtpPort')
  try:
    smtp_port = int(smtp_port_value) if smtp_port_value is not None else int(SMTP_PORT)
  except Exception:
    smtp_port = int(SMTP_PORT)

  smtp_use_tls_value = configured.get('smtpUseTls')
  smtp_use_tls = bool(smtp_use_tls_value) if smtp_use_tls_value is not None else bool(SMTP_USE_TLS)

  smtp_password = str(configured.get('smtpPassword') or '').strip() or str(SMTP_PASSWORD or '').strip()

  return {
    'smtpHost': str(configured.get('smtpHost') or '').strip() or str(SMTP_HOST or '').strip(),
    'smtpPort': smtp_port,
    'smtpUsername': str(configured.get('smtpUsername') or '').strip() or str(SMTP_USERNAME or '').strip(),
    'smtpPassword': smtp_password,
    'smtpFromEmail': str(configured.get('smtpFromEmail') or '').strip() or str(SMTP_FROM_EMAIL or '').strip(),
    'smtpUseTls': smtp_use_tls,
    'teamsWebhookUrl': str(configured.get('teamsWebhookUrl') or '').strip() or str(TEAMS_WEBHOOK_URL or '').strip(),
    'orbitPortalBaseUrl': str(configured.get('orbitPortalBaseUrl') or '').strip() or str(ORBIT_PORTAL_BASE_URL or '').strip(),
  }


def public_notification_channels_config() -> dict:
  config = get_notification_channels_config()
  return {
    'smtpHost': config.get('smtpHost') or '',
    'smtpPort': int(config.get('smtpPort') or 587),
    'smtpUsername': config.get('smtpUsername') or '',
    'smtpFromEmail': config.get('smtpFromEmail') or '',
    'smtpUseTls': bool(config.get('smtpUseTls')),
    'teamsWebhookUrl': config.get('teamsWebhookUrl') or '',
    'orbitPortalBaseUrl': config.get('orbitPortalBaseUrl') or '',
    'smtpPasswordSet': bool(config.get('smtpPassword')),
  }


def build_orbit_link(workspace: str | None, item_id: str | None = None) -> str:
  config = get_notification_channels_config()
  base_url = str(config.get('orbitPortalBaseUrl') or ORBIT_PORTAL_BASE_URL or 'http://localhost:5173').rstrip('/')
  params = []
  if workspace:
    params.append(f"workspace={urllib.parse.quote(str(workspace))}")
  if item_id:
    params.append(f"itemId={urllib.parse.quote(str(item_id))}")
  query = '&'.join(params)
  return f"{base_url}/?{query}" if query else f"{base_url}/"


def default_notification_preferences() -> dict:
  prefs = {
    category: {
      'inApp': True,
      'email': False,
      'teams': False,
    }
    for category in NOTIFICATION_CATEGORIES
  }
  prefs['inAppLimit'] = 20
  return prefs


def normalize_notification_preferences(raw: dict | None, base: dict | None = None) -> dict:
  normalized = default_notification_preferences()
  if isinstance(base, dict):
    for category in NOTIFICATION_CATEGORIES:
      base_category = base.get(category) if isinstance(base.get(category), dict) else {}
      for channel in NOTIFICATION_CHANNELS:
        if channel in base_category:
          normalized[category][channel] = bool(base_category.get(channel))

  if isinstance(raw, dict):
    for category in NOTIFICATION_CATEGORIES:
      source_category = raw.get(category) if isinstance(raw.get(category), dict) else {}
      for channel in NOTIFICATION_CHANNELS:
        if channel in source_category:
          normalized[category][channel] = bool(source_category.get(channel))
    if 'inAppLimit' in raw:
      try:
        normalized['inAppLimit'] = max(1, min(100, int(raw.get('inAppLimit'))))
      except Exception:
        normalized['inAppLimit'] = default_notification_preferences()['inAppLimit']
  return normalized


def get_notification_preferences_for_email(email: str) -> dict:
  normalized_email = normalize_email(email)
  employee = db.employees.find_one({'email': normalized_email})
  existing = employee.get('notificationPreferences') if isinstance(employee, dict) else None
  normalized = normalize_notification_preferences(existing if isinstance(existing, dict) else None)
  if not employee:
    return normalized
  if existing != normalized:
    db.employees.update_one({'email': normalized_email}, {'$set': {'notificationPreferences': normalized}})
  return normalized


def get_notification_channels_status() -> dict:
  config = get_notification_channels_config()
  return {
    'emailConfigured': bool(config.get('smtpHost') and config.get('smtpFromEmail')),
    'teamsConfigured': bool(config.get('teamsWebhookUrl')),
  }


def send_email_notification(to_email: str, notification: dict):
  config = get_notification_channels_config()
  if not config.get('smtpHost'):
    raise RuntimeError('SMTP host is not configured.')
  if not config.get('smtpFromEmail'):
    raise RuntimeError('SMTP from email is not configured.')
  message = EmailMessage()
  message['Subject'] = f"[Orbit] {notification.get('title') or 'Notification'}"
  message['From'] = config.get('smtpFromEmail') or 'no-reply@orbit.local'
  message['To'] = to_email
  message.set_content(
    f"{notification.get('title') or ''}\n\n{notification.get('message') or ''}\n\nType: {notification.get('type')}\nWorkspace: {notification.get('workspace')}\nOpen in Orbit: {notification.get('link') or build_orbit_link(notification.get('workspace'), notification.get('itemId'))}"
  )

  if bool(config.get('smtpUseTls')):
    context = ssl.create_default_context()
    with smtplib.SMTP(str(config.get('smtpHost')), int(config.get('smtpPort') or 587), timeout=10) as server:
      server.starttls(context=context)
      if config.get('smtpUsername'):
        server.login(str(config.get('smtpUsername')), str(config.get('smtpPassword') or ''))
      server.send_message(message)
  else:
    with smtplib.SMTP(str(config.get('smtpHost')), int(config.get('smtpPort') or 587), timeout=10) as server:
      if config.get('smtpUsername'):
        server.login(str(config.get('smtpUsername')), str(config.get('smtpPassword') or ''))
      server.send_message(message)


def send_teams_notification(notification: dict):
  config = get_notification_channels_config()
  teams_webhook_url = str(config.get('teamsWebhookUrl') or '').strip()
  if not teams_webhook_url:
    raise RuntimeError('Teams webhook URL is not configured.')
  title = f"Orbit: {notification.get('title') or 'Notification'}"
  message = str(notification.get('message') or '')
  facts = [
    {'title': 'Type', 'value': str(notification.get('type') or '-')},
    {'title': 'Workspace', 'value': str(notification.get('workspace') or '-')},
    {'title': 'Time', 'value': str(notification.get('createdAt') or now_iso())},
  ]
  target_link = str(notification.get('link') or build_orbit_link(notification.get('workspace'), notification.get('itemId')))

  adaptive_payload = {
    'type': 'message',
    'attachments': [
      {
        'contentType': 'application/vnd.microsoft.card.adaptive',
        'content': {
          '$schema': 'http://adaptivecards.io/schemas/adaptive-card.json',
          'type': 'AdaptiveCard',
          'version': '1.4',
          'body': [
            {'type': 'TextBlock', 'text': title, 'weight': 'Bolder', 'size': 'Medium', 'wrap': True},
            {'type': 'TextBlock', 'text': message, 'wrap': True},
            {'type': 'FactSet', 'facts': facts},
          ],
          'actions': [{'type': 'Action.OpenUrl', 'title': 'Open in Orbit', 'url': target_link}],
        },
      }
    ],
  }

  message_card_payload = {
    '@type': 'MessageCard',
    '@context': 'https://schema.org/extensions',
    'summary': title,
    'themeColor': 'D67A2A',
    'title': title,
    'text': message,
    'sections': [{'facts': facts}],
    'potentialAction': [
      {
        '@type': 'OpenUri',
        'name': 'Open in Orbit',
        'targets': [{'os': 'default', 'uri': target_link}],
      }
    ],
  }

  def post_payload(payload: dict):
    request = urllib.request.Request(
      teams_webhook_url,
      data=jsonlib.dumps(payload).encode('utf-8'),
      headers={'Content-Type': 'application/json'},
      method='POST',
    )
    with urllib.request.urlopen(request, timeout=8):
      pass

  try:
    post_payload(adaptive_payload)
  except Exception as first_error:
    try:
      post_payload(message_card_payload)
    except Exception as second_error:
      raise RuntimeError(f'Teams webhook failed. Adaptive error: {first_error}. MessageCard error: {second_error}') from second_error


def dispatch_notification_channels(actor: dict, notifications: list[dict], preferences: dict):
  channel_status = get_notification_channels_status()
  global_email_enabled = bool(preferences.get('all', {}).get('email', False))
  global_teams_enabled = bool(preferences.get('all', {}).get('teams', False))

  def audit_delivery(channel: str, notification: dict, status_value: str, error_message: str | None = None, delivery_key: str | None = None, forced: bool = False):
    db.notification_delivery_audit.insert_one(
      {
        'id': f"NLOG-{uuid.uuid4().hex[:12]}",
        'createdAt': now_iso(),
        'recipientEmail': actor.get('email'),
        'channel': channel,
        'status': status_value,
        'error': str(error_message or ''),
        'deliveryKey': delivery_key,
        'forced': bool(forced),
        'notificationId': notification.get('id'),
        'notificationType': notification.get('type'),
        'notificationTitle': notification.get('title'),
        'notificationMessage': notification.get('message'),
        'workspace': notification.get('workspace'),
      }
    )

  def attempt_channel_delivery(channel: str, notification: dict, *, force: bool = False):
    if channel == 'email' and not channel_status.get('emailConfigured'):
      audit_delivery(channel, notification, 'failed', 'Email channel is not configured.', forced=force)
      return
    if channel == 'teams' and not channel_status.get('teamsConfigured'):
      audit_delivery(channel, notification, 'failed', 'Teams channel is not configured.', forced=force)
      return

    delivery_key = None
    if not force:
      delivery_key = f"{actor.get('email')}|{channel}|{notification.get('id')}|{notification.get('createdAt')}"
      inserted = db.notification_delivery_logs.update_one(
        {'deliveryKey': delivery_key},
        {
          '$setOnInsert': {
            'deliveryKey': delivery_key,
            'email': actor.get('email'),
            'channel': channel,
            'notificationId': notification.get('id'),
            'createdAt': now_iso(),
          }
        },
        upsert=True,
      )
      if inserted.upserted_id is None:
        audit_delivery(channel, notification, 'skipped_duplicate', delivery_key=delivery_key, forced=force)
        return

    try:
      if channel == 'email':
        send_email_notification(actor.get('email'), notification)
      else:
        send_teams_notification(notification)
      audit_delivery(channel, notification, 'sent', delivery_key=delivery_key, forced=force)
    except Exception as exc:
      if delivery_key:
        db.notification_delivery_logs.delete_one({'deliveryKey': delivery_key})
      audit_delivery(channel, notification, 'failed', str(exc), delivery_key=delivery_key, forced=force)

  for item in notifications:
    category = str(item.get('type') or '').lower()
    category_prefs = preferences.get(category, {})
    category_email_enabled = bool(category_prefs.get('email', False))
    category_teams_enabled = bool(category_prefs.get('teams', False))
    send_email = global_email_enabled or category_email_enabled
    send_teams = global_teams_enabled or category_teams_enabled

    if send_email:
      attempt_channel_delivery('email', item, force=False)
    else:
      audit_delivery('email', item, 'skipped_disabled', 'Email channel disabled in user preferences.', forced=False)

    if send_teams:
      attempt_channel_delivery('teams', item, force=False)
    else:
      audit_delivery('teams', item, 'skipped_disabled', 'Teams channel disabled in user preferences.', forced=False)


def safe_dispatch_notification_channels(actor: dict, notifications: list[dict], preferences: dict):
  try:
    dispatch_notification_channels(actor, notifications, preferences)
  except Exception:
    # Keep in-app notifications available even if channel delivery fails.
    pass


def get_actor(request: Request) -> dict:
  auth = getattr(request.state, 'auth', {}) or {}
  email = normalize_email(auth.get('email') or auth.get('sub'))
  if not email:
    raise HTTPException(status_code=401, detail={'message': 'Unauthorized'})

  role = normalize_item(auth.get('role')) or 'employee'
  name = normalize_item(auth.get('name')) or email
  return {'email': email, 'name': name, 'role': role}


def role_label(role: str) -> str:
  mapping = {
    'employee': 'Employee',
    'supervisor': 'Supervisor',
    'admin': 'Admin',
    'super_admin': 'Super Admin',
  }
  return mapping.get(role, role.title())


def currency_symbol(currency: str) -> str:
  return {'USD': '$', 'EUR': '€', 'AED': 'AED '}.get(currency.upper(), f'{currency.upper()} ')


def format_money(amount: float, currency: str) -> str:
  symbol = currency_symbol(currency)
  if symbol.endswith(' '):
    return f"{symbol}{amount:,.2f}"
  return f"{symbol}{amount:,.2f}"


def parse_iso_date(date_text: str | None):
  if not date_text:
    return None
  try:
    return datetime.strptime(str(date_text), '%Y-%m-%d').date()
  except Exception:
    return None


def format_date_short(date_text: str | None) -> str:
  parsed = parse_iso_date(date_text)
  if not parsed:
    return str(date_text or '')
  return parsed.strftime('%b %d')


def format_date_long(date_text: str | None) -> str:
  parsed = parse_iso_date(date_text)
  if not parsed:
    return str(date_text or '')
  return parsed.strftime('%b %d, %Y')


def parse_iso_timestamp(ts: str | None) -> datetime:
  if not ts:
    return datetime.min
  raw = str(ts).strip()
  if not raw:
    return datetime.min
  try:
    return datetime.fromisoformat(raw.replace('Z', '+00:00'))
  except Exception:
    return datetime.min


def map_travel_status(stage: str) -> str:
  if stage == 'booked':
    return 'completed'
  if stage == 'supervisor_approved':
    return 'approved'
  return 'pending'


def leave_days_between(from_date: str, to_date: str) -> int:
  from_parsed = parse_iso_date(from_date)
  to_parsed = parse_iso_date(to_date)
  if not from_parsed or not to_parsed:
    raise HTTPException(status_code=400, detail={'message': 'Dates must be in YYYY-MM-DD format.'})
  if to_parsed < from_parsed:
    raise HTTPException(status_code=400, detail={'message': 'toDate must be on or after fromDate.'})
  return int((to_parsed - from_parsed).days) + 1


def require_admin(actor: dict):
  if actor.get('role') not in {'admin', 'super_admin'}:
    raise HTTPException(status_code=403, detail={'message': 'Only admin can perform this action.'})


def require_news_moderator(actor: dict):
  if actor.get('role') not in {'supervisor', 'admin', 'super_admin'}:
    raise HTTPException(status_code=403, detail={'message': 'Only supervisor/admin can perform this action.'})


def get_document_storage_config() -> dict:
  settings = get_settings()
  configured = settings.get('documentStorage') if isinstance(settings.get('documentStorage'), dict) else {}
  endpoint_url = str(configured.get('endpointUrl') or '').strip() or str(S3_ENDPOINT_URL or '').strip()
  region = str(configured.get('region') or '').strip() or str(S3_REGION or 'us-east-1')
  access_key_id = str(configured.get('accessKeyId') or '').strip() or str(S3_ACCESS_KEY_ID or '').strip()
  secret_access_key = str(configured.get('secretAccessKey') or '').strip() or str(S3_SECRET_ACCESS_KEY or '').strip()
  bucket = str(configured.get('bucket') or '').strip() or str(S3_BUCKET or '').strip()
  force_path_style_value = configured.get('forcePathStyle')
  force_path_style = bool(force_path_style_value) if force_path_style_value is not None else bool(S3_FORCE_PATH_STYLE)
  return {
    'endpointUrl': endpoint_url,
    'region': region,
    'accessKeyId': access_key_id,
    'secretAccessKey': secret_access_key,
    'bucket': bucket,
    'forcePathStyle': force_path_style,
  }


def public_document_storage_config() -> dict:
  config = get_document_storage_config()
  return {
    'endpointUrl': config.get('endpointUrl') or '',
    'region': config.get('region') or 'us-east-1',
    'accessKeyId': config.get('accessKeyId') or '',
    'bucket': config.get('bucket') or '',
    'forcePathStyle': bool(config.get('forcePathStyle')),
    'secretAccessKeySet': bool(config.get('secretAccessKey')),
  }


def document_storage_status() -> dict:
  config = get_document_storage_config()
  ready = bool(config.get('endpointUrl') and config.get('accessKeyId') and config.get('secretAccessKey') and config.get('bucket'))
  return {'configured': ready}


def get_s3_client():
  config = get_document_storage_config()
  if not config.get('bucket'):
    raise HTTPException(status_code=500, detail={'message': 'Document storage bucket is not configured.'})

  client_kwargs: dict = {
    'service_name': 's3',
    'region_name': str(config.get('region') or 'us-east-1'),
    'aws_access_key_id': config.get('accessKeyId') or None,
    'aws_secret_access_key': config.get('secretAccessKey') or None,
  }
  endpoint_url = str(config.get('endpointUrl') or '').strip()
  if endpoint_url:
    client_kwargs['endpoint_url'] = endpoint_url
  if config.get('forcePathStyle'):
    client_kwargs['config'] = boto3.session.Config(s3={'addressing_style': 'path'})
  client = boto3.client(**client_kwargs)
  return client, str(config.get('bucket'))


def ensure_bucket_exists():
  client, bucket = get_s3_client()
  try:
    client.head_bucket(Bucket=bucket)
    return
  except Exception:
    try:
      client.create_bucket(Bucket=bucket)
    except Exception as exc:
      raise HTTPException(status_code=500, detail={'message': f'Unable to access/create S3 bucket "{bucket}": {exc}'}) from exc


def sanitize_filename(name: str) -> str:
  cleaned = re.sub(r'[^A-Za-z0-9._-]+', '-', str(name or '').strip())
  return cleaned[:160] or f"file-{uuid.uuid4().hex[:8]}"


def store_document_bytes(storage_key: str, content: bytes, content_type: str) -> dict:
  try:
    ensure_bucket_exists()
    client, bucket = get_s3_client()
    client.put_object(
      Bucket=bucket,
      Key=storage_key,
      Body=content,
      ContentType=content_type,
    )
    return {'bucket': bucket, 'key': storage_key}
  except HTTPException:
    raise
  except Exception as exc:
    raise HTTPException(status_code=500, detail={'message': f'Document upload failed to S3 storage: {exc}'}) from exc


def load_document_bytes(bucket: str, storage_key: str) -> bytes:
  try:
    client, _ = get_s3_client()
    payload = client.get_object(Bucket=bucket, Key=storage_key)
    body = payload.get('Body')
    return body.read() if body else b''
  except Exception as exc:
    raise HTTPException(status_code=500, detail={'message': f'Unable to read document from S3 storage: {exc}'}) from exc


def parse_tags(raw_tags: str | None) -> list[str]:
  if not raw_tags:
    return []
  values = [segment.strip().lower() for segment in str(raw_tags).split(',')]
  cleaned = []
  for value in values:
    if not value:
      continue
    if value not in cleaned:
      cleaned.append(value)
  return cleaned[:20]


def markdown_to_text(content: str) -> str:
  text = str(content or '')
  text = re.sub(r'```[\s\S]*?```', ' ', text)
  text = re.sub(r'`([^`]+)`', r'\1', text)
  text = re.sub(r'!\[[^\]]*\]\([^)]+\)', ' ', text)
  text = re.sub(r'\[([^\]]+)\]\([^)]+\)', r'\1', text)
  text = re.sub(r'[#>*_~\-]+', ' ', text)
  text = re.sub(r'\s+', ' ', text).strip()
  return text


def extract_pdf_text(content: bytes) -> str:
  try:
    reader = PdfReader(io.BytesIO(content))
    extracted = []
    for page in reader.pages[:50]:
      extracted.append(page.extract_text() or '')
    text = '\n'.join(extracted).strip()
    return re.sub(r'\s+', ' ', text)
  except Exception:
    return ''


def extract_index_text(file_name: str, content_type: str | None, content: bytes) -> str:
  file_lower = str(file_name or '').lower()
  mime = str(content_type or '').lower()
  if file_lower.endswith('.md') or 'markdown' in mime or file_lower.endswith('.txt'):
    try:
      decoded = content.decode('utf-8', errors='ignore')
    except Exception:
      decoded = ''
    return markdown_to_text(decoded)
  if file_lower.endswith('.pdf') or mime == 'application/pdf':
    return extract_pdf_text(content)
  return ''


def create_system_notification(notification_type: str, workspace: str, item_id: str | None, title: str, message: str, *, priority: str = 'normal', recipient_email: str | None = None):
  created_at = now_iso()
  notification = build_notification(
    notification_type,
    workspace,
    title,
    message,
    created_at,
    f"{item_id or 'event'}-{uuid.uuid4().hex[:8]}",
    priority,
  )
  if item_id:
    notification['itemId'] = item_id
    notification['link'] = build_orbit_link(workspace, item_id)
  notification['recipientEmail'] = normalize_email(recipient_email) if recipient_email else None
  db.system_notifications.insert_one(notification)
  return strip_mongo_id(notification)


def audit_document_event(actor: dict, action: str, target_type: str, target_id: str, message: str, metadata: dict | None = None):
  db.document_library_audit.insert_one(
    {
      'id': f"DAUD-{uuid.uuid4().hex[:12]}",
      'action': action,
      'targetType': target_type,
      'targetId': target_id,
      'message': message,
      'metadata': metadata or {},
      'actorEmail': actor.get('email'),
      'actorName': actor.get('name'),
      'createdAt': now_iso(),
    }
  )


def serialize_document_summary(document: dict) -> dict:
  return {
    'id': document.get('id'),
    'title': document.get('title'),
    'description': document.get('description') or '',
    'categoryId': document.get('categoryId'),
    'categoryName': document.get('categoryName'),
    'tags': document.get('tags') or [],
    'latestVersion': int(document.get('latestVersion') or 1),
    'latestVersionId': document.get('latestVersionId'),
    'latestFileName': document.get('latestFileName'),
    'latestContentType': document.get('latestContentType') or '',
    'latestSizeBytes': int(document.get('latestSizeBytes') or 0),
    'latestUploadedAt': document.get('latestUploadedAt'),
    'latestUploadedByEmail': document.get('latestUploadedByEmail'),
    'createdAt': document.get('createdAt'),
    'createdByEmail': document.get('createdByEmail'),
    'updatedAt': document.get('updatedAt'),
    'updatedByEmail': document.get('updatedByEmail'),
  }

def ensure_general_social_feed() -> dict:
  existing = db.social_feeds.find_one({'id': 'FEED-GENERAL'})
  if existing:
    return existing
  now = now_iso()
  document = {
    'id': 'FEED-GENERAL',
    'name': 'General',
    'description': 'Non-deletable company-wide feed for everyone.',
    'isGeneral': True,
    'createdByEmail': 'system@orbit',
    'createdByName': 'Orbit System',
    'createdAt': now,
    'updatedAt': now,
  }
  db.social_feeds.insert_one(document)
  return document


def ensure_general_subscription(email: str):
  general = ensure_general_social_feed()
  db.social_subscriptions.update_one(
    {'email': normalize_email(email), 'feedId': general['id']},
    {'$setOnInsert': {'email': normalize_email(email), 'feedId': general['id'], 'createdAt': now_iso()}},
    upsert=True,
  )


def social_handle_from_email(email: str) -> str:
  normalized = normalize_email(email)
  return normalized.split('@')[0] if '@' in normalized else normalized


def extract_mentioned_emails(text: str) -> list[str]:
  handles = {item.lower() for item in re.findall(r'@([a-zA-Z0-9._-]{1,64})', str(text or ''))}
  if not handles:
    return []
  employees = list(db.employees.find({}, {'_id': 0, 'email': 1}))
  matches = []
  for employee in employees:
    email = normalize_email(employee.get('email'))
    if not email:
      continue
    if social_handle_from_email(email).lower() in handles:
      matches.append(email)
  return sorted(list(set(matches)))


def enrich_social_posts(actor: dict, posts: list[dict]) -> list[dict]:
  if not posts:
    return []
  post_ids = [post.get('id') for post in posts if post.get('id')]
  liked_post_ids = {
    like.get('postId')
    for like in db.social_post_likes.find({'postId': {'$in': post_ids}, 'email': actor.get('email')}, {'_id': 0, 'postId': 1})
    if like.get('postId')
  }

  parent_ids = {post.get('quotePostId') for post in posts if post.get('quotePostId')}
  parent_ids.update({post.get('parentPostId') for post in posts if post.get('parentPostId')})
  parent_map = {
    item.get('id'): item
    for item in db.social_posts.find({'id': {'$in': list(parent_ids)}}, {'_id': 0, 'id': 1, 'text': 1, 'postedByName': 1, 'postedByEmail': 1})
  }

  enriched = []
  for post in posts:
    post_id = post.get('id')
    likes_count = db.social_post_likes.count_documents({'postId': post_id})
    replies_count = db.social_posts.count_documents({'parentPostId': post_id, 'postType': 'reply'})
    quotes_count = db.social_posts.count_documents({'quotePostId': post_id, 'postType': 'quote'})
    base = {
      **post,
      'likesCount': likes_count,
      'repliesCount': replies_count,
      'quotesCount': quotes_count,
      'likedByMe': post_id in liked_post_ids,
      'canDelete': actor.get('role') in {'admin', 'super_admin'} or post.get('postedByEmail') == actor.get('email'),
      'authorHandle': social_handle_from_email(post.get('postedByEmail') or ''),
    }
    quote_parent_id = post.get('quotePostId')
    reply_parent_id = post.get('parentPostId')
    if quote_parent_id and quote_parent_id in parent_map:
      parent = parent_map[quote_parent_id]
      base['quotedPost'] = {
        'id': parent.get('id'),
        'text': parent.get('text'),
        'postedByName': parent.get('postedByName'),
        'authorHandle': social_handle_from_email(parent.get('postedByEmail') or ''),
      }
    if reply_parent_id and reply_parent_id in parent_map:
      parent = parent_map[reply_parent_id]
      base['replyToPost'] = {
        'id': parent.get('id'),
        'text': parent.get('text'),
        'postedByName': parent.get('postedByName'),
        'authorHandle': social_handle_from_email(parent.get('postedByEmail') or ''),
      }
    enriched.append(base)
  return enriched


def build_notification(notification_type: str, workspace: str, title: str, message: str, created_at: str | None, item_id: str | None = None, priority: str = 'normal'):
  normalized_created_at = created_at or now_iso()
  suffix = item_id or uuid.uuid4().hex[:8]
  return {
    'id': f"{notification_type}-{workspace}-{suffix}",
    'type': notification_type,
    'workspace': workspace,
    'itemId': item_id,
    'title': title,
    'message': message,
    'priority': priority,
    'createdAt': normalized_created_at,
    'link': build_orbit_link(workspace, item_id),
  }


def sanitize_rich_html(raw_html: str) -> str:
  html = str(raw_html or '')
  html = re.sub(r'<script[\s\S]*?>[\s\S]*?</script>', '', html, flags=re.IGNORECASE)
  html = re.sub(r'\son\w+="[^"]*"', '', html, flags=re.IGNORECASE)
  html = re.sub(r"\son\w+='[^']*'", '', html, flags=re.IGNORECASE)
  html = re.sub(r'javascript:', '', html, flags=re.IGNORECASE)
  return html.strip()


@app.get('/api/health')
def health():
  return {'ok': True, 'service': 'evolvus-orbit-api-fastapi'}


@app.post('/api/auth/session')
def auth_session(payload: dict = Body(default={})):  # noqa: B008
  email = normalize_email(payload.get('email'))
  if not email:
    raise HTTPException(status_code=400, detail={'message': 'Valid email is required.'})

  settings = get_settings()
  domain = email.split('@')[1] if '@' in email else ''
  if (not ALLOW_ANY_DOMAIN) and domain not in settings.get('acceptedDomains', []):
    raise HTTPException(status_code=403, detail={'message': f'Email domain "{domain}" is not allowed by settings.'})

  employee = db.employees.find_one({'email': email})
  if not employee:
    employee = {
      'email': email,
      'name': payload.get('name') or email,
      'role': 'super_admin' if email == SUPER_ADMIN_EMAIL else 'admin',
      'notificationPreferences': default_notification_preferences(),
    }
    db.employees.insert_one(employee)
  elif email == SUPER_ADMIN_EMAIL and employee.get('role') != 'super_admin':
    db.employees.update_one({'email': email}, {'$set': {'role': 'super_admin'}})
    employee['role'] = 'super_admin'
  if not isinstance(employee.get('notificationPreferences'), dict):
    employee['notificationPreferences'] = default_notification_preferences()
    db.employees.update_one({'email': email}, {'$set': {'notificationPreferences': employee['notificationPreferences']}})

  session = {'email': employee['email'], 'name': employee['name'], 'role': employee['role']}
  ensure_general_subscription(employee['email'])
  token = create_access_token(session)
  return {**session, 'token': token}


@app.get('/api/settings')
def settings_bundle(request: Request):
  actor = get_actor(request)
  settings = get_settings()
  settings['leavePolicies'] = get_leave_policies(settings)
  notification_preferences = get_notification_preferences_for_email(actor['email'])
  return {
    'settings': settings,
    'employees': get_employees(),
    'projects': get_projects(),
    'notificationPreferences': notification_preferences,
    'notificationChannels': get_notification_channels_status(),
    'notificationChannelsConfig': public_notification_channels_config(),
    'documentStorage': document_storage_status(),
    'documentStorageConfig': public_document_storage_config(),
  }


@app.put('/api/settings/notification-preferences')
def set_notification_preferences(request: Request, payload: dict = Body(default={})):  # noqa: B008
  actor = get_actor(request)
  current = get_notification_preferences_for_email(actor['email'])
  updated = normalize_notification_preferences(payload, current)
  db.employees.update_one({'email': actor['email']}, {'$set': {'notificationPreferences': updated}})
  return {'notificationPreferences': updated}


@app.put('/api/settings/notification-channels')
def set_notification_channels(request: Request, payload: dict = Body(default={})):  # noqa: B008
  actor = get_actor(request)
  require_admin(actor)

  current_settings = get_settings()
  existing = current_settings.get('notificationChannels') if isinstance(current_settings.get('notificationChannels'), dict) else {}

  smtp_host = str(payload.get('smtpHost') or existing.get('smtpHost') or '').strip()
  smtp_username = str(payload.get('smtpUsername') or existing.get('smtpUsername') or '').strip()
  smtp_from_email = str(payload.get('smtpFromEmail') or existing.get('smtpFromEmail') or '').strip()
  teams_webhook_url = str(payload.get('teamsWebhookUrl') or existing.get('teamsWebhookUrl') or '').strip()
  orbit_portal_base_url = str(payload.get('orbitPortalBaseUrl') or existing.get('orbitPortalBaseUrl') or '').strip()

  try:
    smtp_port = int(payload.get('smtpPort') if payload.get('smtpPort') is not None else existing.get('smtpPort') or 587)
  except Exception:
    raise HTTPException(status_code=400, detail={'message': 'smtpPort must be a valid number.'})
  if smtp_port <= 0:
    raise HTTPException(status_code=400, detail={'message': 'smtpPort must be greater than 0.'})

  if payload.get('smtpUseTls') is None:
    smtp_use_tls = bool(existing.get('smtpUseTls')) if existing.get('smtpUseTls') is not None else bool(SMTP_USE_TLS)
  else:
    smtp_use_tls = bool(payload.get('smtpUseTls'))

  if 'smtpPassword' in payload and str(payload.get('smtpPassword') or '').strip():
    smtp_password = str(payload.get('smtpPassword')).strip()
  else:
    smtp_password = str(existing.get('smtpPassword') or '').strip()

  normalized = {
    'smtpHost': smtp_host,
    'smtpPort': smtp_port,
    'smtpUsername': smtp_username,
    'smtpPassword': smtp_password,
    'smtpFromEmail': smtp_from_email,
    'smtpUseTls': smtp_use_tls,
    'teamsWebhookUrl': teams_webhook_url,
    'orbitPortalBaseUrl': orbit_portal_base_url,
  }

  db.settings.update_one({'_singleton': 'settings'}, {'$set': {'notificationChannels': normalized}})
  return {
    'notificationChannelsConfig': public_notification_channels_config(),
    'notificationChannels': get_notification_channels_status(),
  }


@app.put('/api/settings/document-storage')
def set_document_storage(request: Request, payload: dict = Body(default={})):  # noqa: B008
  actor = get_actor(request)
  require_admin(actor)

  current_settings = get_settings()
  existing = current_settings.get('documentStorage') if isinstance(current_settings.get('documentStorage'), dict) else {}

  endpoint_url = str(payload.get('endpointUrl') if payload.get('endpointUrl') is not None else existing.get('endpointUrl') or '').strip()
  region = str(payload.get('region') if payload.get('region') is not None else existing.get('region') or 'us-east-1').strip() or 'us-east-1'
  access_key_id = str(payload.get('accessKeyId') if payload.get('accessKeyId') is not None else existing.get('accessKeyId') or '').strip()
  bucket = str(payload.get('bucket') if payload.get('bucket') is not None else existing.get('bucket') or '').strip()

  if payload.get('forcePathStyle') is None:
    force_path_style = bool(existing.get('forcePathStyle')) if existing.get('forcePathStyle') is not None else bool(S3_FORCE_PATH_STYLE)
  else:
    force_path_style = bool(payload.get('forcePathStyle'))

  if 'secretAccessKey' in payload and str(payload.get('secretAccessKey') or '').strip():
    secret_access_key = str(payload.get('secretAccessKey')).strip()
  else:
    secret_access_key = str(existing.get('secretAccessKey') or '').strip()

  normalized = {
    'endpointUrl': endpoint_url,
    'region': region,
    'accessKeyId': access_key_id,
    'secretAccessKey': secret_access_key,
    'bucket': bucket,
    'forcePathStyle': force_path_style,
  }
  db.settings.update_one({'_singleton': 'settings'}, {'$set': {'documentStorage': normalized}})

  return {
    'documentStorageConfig': public_document_storage_config(),
    'documentStorage': document_storage_status(),
  }


@app.post('/api/settings/notification-test')
def send_notification_test(request: Request, payload: dict = Body(default={})):  # noqa: B008
  actor = get_actor(request)
  requested_channels = payload.get('channels')
  if isinstance(requested_channels, list) and requested_channels:
    channels = [str(item).lower() for item in requested_channels if str(item).lower() in {'email', 'teams'}]
  else:
    channels = ['email', 'teams']

  now = now_iso()
  notification = build_notification(
    'news',
    'news',
    'Orbit test notification',
    f"Test sent at {now}. If this arrives, channel integration is working.",
    now,
    f"test-{uuid.uuid4().hex[:8]}",
  )
  preferences = get_notification_preferences_for_email(actor['email'])
  force = bool(payload.get('force', True))

  results: dict[str, str] = {}
  for channel in channels:
    if channel == 'email':
      if not get_notification_channels_status().get('emailConfigured'):
        results['email'] = 'Email channel is not configured on server.'
        continue
      if not force and not bool(preferences.get('all', {}).get('email', False)):
        results['email'] = 'Email is disabled in your Preferences (All Notifications).'
        continue
      try:
        send_email_notification(actor['email'], notification)
        results['email'] = f"Sent test email to {actor['email']}."
      except Exception as exc:
        results['email'] = f'Email send failed: {exc}'
    elif channel == 'teams':
      if not get_notification_channels_status().get('teamsConfigured'):
        results['teams'] = 'Teams webhook is not configured on server.'
        continue
      if not force and not bool(preferences.get('all', {}).get('teams', False)):
        results['teams'] = 'Teams is disabled in your Preferences (All Notifications).'
        continue
      try:
        send_teams_notification(notification)
        results['teams'] = 'Sent test message to configured Teams webhook.'
      except Exception as exc:
        results['teams'] = f'Teams send failed: {exc}'

  return {
    'ok': True,
    'force': force,
    'results': results,
    'timestamp': now,
  }


@app.get('/api/settings/notification-audit')
def notification_audit(
  request: Request,
  limit: int = Query(default=100, ge=1, le=500),  # noqa: B008
  channel: str | None = Query(default=None),  # noqa: B008
  status_value: str | None = Query(default=None, alias='status'),  # noqa: B008
):
  actor = get_actor(request)
  require_admin(actor)

  query: dict = {}
  normalized_channel = normalize_item(channel).lower() if channel else ''
  if normalized_channel in {'email', 'teams'}:
    query['channel'] = normalized_channel

  normalized_status = normalize_item(status_value).lower() if status_value else ''
  if normalized_status in {'sent', 'failed', 'skipped_duplicate', 'skipped_disabled'}:
    query['status'] = normalized_status

  items = list(db.notification_delivery_audit.find(query, {'_id': 0}).sort('createdAt', -1).limit(limit))
  return {'items': items}


@app.put('/api/settings/date-format')
def set_date_format(payload: dict = Body(default={})):  # noqa: B008
  date_format = normalize_item(payload.get('dateFormat'))
  if not date_format:
    raise HTTPException(status_code=400, detail={'message': 'dateFormat is required.'})

  db.settings.update_one({'_singleton': 'settings'}, {'$set': {'dateFormat': date_format}})
  return {'dateFormat': date_format}


@app.put('/api/settings/base-currency')
def set_base_currency(payload: dict = Body(default={})):  # noqa: B008
  currency = normalize_item(payload.get('baseCurrency')).upper()
  if not currency:
    raise HTTPException(status_code=400, detail={'message': 'baseCurrency is required.'})

  settings = get_settings()
  if currency not in settings.get('currencies', []):
    raise HTTPException(status_code=400, detail={'message': 'Base currency must be in currency list.'})

  db.settings.update_one({'_singleton': 'settings'}, {'$set': {'baseCurrency': currency}})
  return {'baseCurrency': currency}


@app.post('/api/settings/leave-policies')
def add_leave_policy(payload: dict = Body(default={})):  # noqa: B008
  leave_type = normalize_item(payload.get('type'))
  try:
    annual_quota = int(payload.get('annualQuota'))
  except Exception:
    raise HTTPException(status_code=400, detail={'message': 'annualQuota must be a valid integer.'})

  if not leave_type:
    raise HTTPException(status_code=400, detail={'message': 'Leave type is required.'})
  if annual_quota < 0:
    raise HTTPException(status_code=400, detail={'message': 'annualQuota cannot be negative.'})

  settings = get_settings()
  policies = get_leave_policies(settings)
  existing_index = next((index for index, policy in enumerate(policies) if normalize_item(policy.get('type')) == leave_type), None)
  updated = {'type': leave_type, 'annualQuota': annual_quota}
  if existing_index is None:
    policies.append(updated)
  else:
    policies[existing_index] = updated

  db.settings.update_one(
    {'_singleton': 'settings'},
    {
      '$set': {'leavePolicies': policies},
      '$unset': {'leaveTypes': '', 'annualLeaveQuota': ''},
    },
  )
  return {'leavePolicies': policies}


@app.delete('/api/settings/leave-policies/{leave_type}')
def remove_leave_policy(leave_type: str = FPath(...)):  # noqa: B008
  target = normalize_item(leave_type)
  settings = get_settings()
  policies = get_leave_policies(settings)
  existing = [policy for policy in policies if normalize_item(policy.get('type')) == target]
  if not existing:
    raise HTTPException(status_code=404, detail={'message': 'Leave policy not found.'})

  next_policies = [policy for policy in policies if normalize_item(policy.get('type')) != target]
  db.settings.update_one(
    {'_singleton': 'settings'},
    {
      '$set': {'leavePolicies': next_policies},
      '$unset': {'leaveTypes': '', 'annualLeaveQuota': ''},
    },
  )
  return {'leavePolicies': next_policies}


@app.post('/api/settings/domains')
def add_domain(payload: dict = Body(default={})):  # noqa: B008
  domain = normalize_item(payload.get('domain')).lower()
  if not domain:
    raise HTTPException(status_code=400, detail={'message': 'Invalid domain.'})

  db.settings.update_one({'_singleton': 'settings'}, {'$addToSet': {'acceptedDomains': domain}})
  return {'acceptedDomains': get_settings().get('acceptedDomains', [])}


@app.delete('/api/settings/domains/{domain}')
def remove_domain(domain: str = FPath(...)):  # noqa: B008
  normalized = normalize_item(domain).lower()
  settings = get_settings()
  domains = settings.get('acceptedDomains', [])
  if normalized not in domains:
    raise HTTPException(status_code=404, detail={'message': 'Domain not found.'})

  db.settings.update_one({'_singleton': 'settings'}, {'$pull': {'acceptedDomains': normalized}})
  return {'acceptedDomains': get_settings().get('acceptedDomains', [])}


@app.post('/api/settings/config/{key}')
def add_config_item(key: str, payload: dict = Body(default={})):  # noqa: B008
  if key not in CONFIG_KEYS:
    raise HTTPException(status_code=400, detail={'message': 'Invalid settings list key.'})

  value = normalize_item(payload.get('item'))
  if key == 'currencies':
    value = value.upper()
  if not value:
    raise HTTPException(status_code=400, detail={'message': 'Item value is required.'})

  db.settings.update_one({'_singleton': 'settings'}, {'$addToSet': {key: value}})
  return {'items': get_settings().get(key, [])}


@app.delete('/api/settings/config/{key}/{item}')
def remove_config_item(key: str, item: str):
  if key not in CONFIG_KEYS:
    raise HTTPException(status_code=400, detail={'message': 'Invalid settings list key.'})

  value = normalize_item(item)
  if key == 'currencies':
    value = value.upper()

  settings = get_settings()
  items = settings.get(key, [])

  if key == 'currencies' and value == settings.get('baseCurrency'):
    raise HTTPException(status_code=409, detail={'message': 'Cannot remove the selected base currency.'})

  if value not in items:
    raise HTTPException(status_code=404, detail={'message': 'Item not found.'})

  db.settings.update_one({'_singleton': 'settings'}, {'$pull': {key: value}})
  return {'items': get_settings().get(key, [])}


@app.post('/api/settings/employees')
def add_employee(response: Response, payload: dict = Body(default={})):  # noqa: B008
  email = normalize_email(payload.get('email'))
  name = payload.get('name')
  role = payload.get('role')

  if not email or not name or not role:
    raise HTTPException(status_code=400, detail={'message': 'Invalid employee payload.'})

  domain = email.split('@')[1] if '@' in email else ''
  settings = get_settings()
  if (not ALLOW_ANY_DOMAIN) and domain not in settings.get('acceptedDomains', []):
    raise HTTPException(status_code=400, detail={'message': 'Employee email domain is not in allowlist.'})

  existing = db.employees.find_one({'email': email})
  document = {'email': email, 'name': name, 'role': role}

  if existing:
    db.employees.update_one({'email': email}, {'$set': {'name': name, 'role': role}})
    response.status_code = status.HTTP_200_OK
    return document

  db.employees.insert_one(document)
  response.status_code = status.HTTP_201_CREATED
  return document


@app.delete('/api/settings/employees/{email}')
def delete_employee(email: str):
  target = normalize_email(email)
  existing = db.employees.find_one({'email': target})
  if not existing:
    raise HTTPException(status_code=404, detail={'message': 'Employee not found.'})

  assigned_project = db.projects.find_one({'supervisorEmail': target})
  if assigned_project:
    raise HTTPException(status_code=409, detail={'message': 'Employee is assigned as project supervisor. Reassign project first.'})

  db.employees.delete_one({'email': target})
  return {'ok': True}


@app.post('/api/settings/projects')
def add_project(response: Response, payload: dict = Body(default={})):  # noqa: B008
  code = normalize_item(payload.get('code')).upper()
  name = payload.get('name')
  supervisor_email = normalize_email(payload.get('supervisorEmail'))

  if not code or not name or not supervisor_email:
    raise HTTPException(status_code=400, detail={'message': 'Project code, name, and supervisorEmail are required.'})

  supervisor = db.employees.find_one({'email': supervisor_email, 'role': {'$in': ['supervisor', 'super_admin']}})
  if not supervisor:
    raise HTTPException(status_code=400, detail={'message': 'Supervisor must exist and have supervisor role.'})

  existing = db.projects.find_one({'code': code})
  document = {'code': code, 'name': name, 'supervisorEmail': supervisor_email}

  if existing:
    db.projects.update_one({'code': code}, {'$set': {'name': name, 'supervisorEmail': supervisor_email}})
    response.status_code = status.HTTP_200_OK
    return document

  db.projects.insert_one(document)
  response.status_code = status.HTTP_201_CREATED
  return document


@app.delete('/api/settings/projects/{code}')
def delete_project(code: str):
  normalized = normalize_item(code).upper()
  existing = db.projects.find_one({'code': normalized})
  if not existing:
    raise HTTPException(status_code=404, detail={'message': 'Project not found.'})

  db.projects.delete_one({'code': normalized})
  return {'ok': True}


@app.get('/api/dashboard')
def dashboard(request: Request):
  actor = get_actor(request)
  base_doc = strip_mongo_id(db.dashboard.find_one({'_singleton': 'dashboard'}) or {})
  today = datetime.utcnow().date()
  year = today.year

  if actor['role'] in {'admin', 'super_admin'}:
    travel_query = {}
    claims_query = {}
  elif actor['role'] == 'supervisor':
    travel_query = {'$or': [{'requesterEmail': actor['email']}, {'supervisorEmail': actor['email']}]}
    claims_query = {'$or': [{'requesterEmail': actor['email']}, {'supervisorEmail': actor['email']}]}
  else:
    travel_query = {'requesterEmail': actor['email']}
    claims_query = {'requesterEmail': actor['email']}

  travel_items = list(db.travel_requests.find(travel_query, {'_id': 0}))
  claims_items = list(db.claims.find(claims_query, {'_id': 0}))
  leave_items = list(db.leave_requests.find(claims_query, {'_id': 0}))

  requester_trips = [item for item in travel_items if item.get('requesterEmail') == actor['email']]
  upcoming = []
  for trip in requester_trips:
    travel_date = parse_iso_date(trip.get('travelDate'))
    if travel_date and travel_date >= today:
      upcoming.append((travel_date, trip))
  upcoming.sort(key=lambda row: row[0])
  next_trip = upcoming[0][1] if upcoming else None

  pending_claims = [item for item in claims_items if item.get('stage') in {'submitted', 'supervisor_approved'}]
  pending_leaves = [item for item in leave_items if item.get('stage') == 'submitted']
  reimbursed_claims = [item for item in claims_items if item.get('stage') == 'reimbursed']
  reimbursed_ytd = 0.0
  for claim in reimbursed_claims:
    claim_date = parse_iso_date(claim.get('expenseDate'))
    if claim_date and claim_date.year == year:
      reimbursed_ytd += float(claim.get('amount') or 0)

  pending_amount = sum(float(item.get('amount') or 0) for item in pending_claims)

  settings = get_settings()
  base_currency = settings.get('baseCurrency') or 'USD'

  claim_summary = {
    'reimbursedYtd': format_money(reimbursed_ytd, base_currency),
    'pendingApproval': format_money(pending_amount, base_currency),
    'nextPayoutDate': format_date_long((today.replace(day=28)).isoformat()),
  }

  requester_leaves = [item for item in leave_items if item.get('requesterEmail') == actor['email']]
  requester_pending_leaves = [item for item in requester_leaves if item.get('stage') == 'submitted']
  requester_approved_leaves = [item for item in requester_leaves if item.get('stage') == 'approved' and item.get('requestKind') == 'leave']
  leave_policies = get_leave_policies(settings)
  leave_quota = sum(int(policy.get('annualQuota') or 0) for policy in leave_policies)
  current_year = today.year
  used_days = 0
  for leave in requester_approved_leaves:
    leave_date = parse_iso_date(leave.get('fromDate'))
    if leave_date and leave_date.year == current_year:
      used_days += int(leave.get('totalDays') or 0)
  remaining_days = max(leave_quota - used_days, 0)

  leave_summary = {
    'annualQuota': f'{leave_quota} days',
    'usedDays': f'{used_days} days',
    'remainingDays': f'{remaining_days} days',
    'pendingApproval': f'{len(requester_pending_leaves)} request(s)',
  }

  claims_sorted = sorted(claims_items, key=lambda item: item.get('updatedAt') or '', reverse=True)[:3]
  claim_entries = []
  icon_map = {'travel': 'transport', 'meals': 'meal', 'hotel': 'hotel'}
  for claim in claims_sorted:
    expense_type = str(claim.get('expenseType') or '')
    icon = icon_map.get(expense_type.lower(), 'hotel')
    claim_entries.append(
      {
        'id': claim.get('id'),
        'icon': icon,
        'title': claim.get('description') or expense_type or 'Expense Claim',
        'meta': f"{format_date_long(claim.get('expenseDate'))} • {expense_type or 'General'}",
        'amount': format_money(float(claim.get('amount') or 0), claim.get('currency') or base_currency),
        'status': (
          'approved'
          if claim.get('stage') == 'reimbursed'
          else 'pending_reimbursement'
          if claim.get('stage') == 'supervisor_approved'
          else 'pending'
        ),
      }
    )

  leave_entries_source = sorted(requester_leaves, key=lambda item: item.get('updatedAt') or '', reverse=True)[:3]
  leave_entries = []
  for leave in leave_entries_source:
    leave_entries.append(
      {
        'id': leave.get('id'),
        'kind': leave.get('requestKind') or 'leave',
        'title': leave.get('reason') or ('Work From Home' if leave.get('requestKind') == 'work_from_home' else leave.get('leaveType') or 'Leave Request'),
        'meta': (
          f"{format_date_long(leave.get('fromDate'))}"
          if leave.get('fromDate') == leave.get('toDate')
          else f"{format_date_long(leave.get('fromDate'))} - {format_date_long(leave.get('toDate'))}"
        ),
        'duration': f"{int(leave.get('totalDays') or 0)} day(s)",
        'status': 'approved' if leave.get('stage') == 'approved' else 'rejected' if leave.get('stage') == 'rejected' else 'pending',
      }
    )

  trip_rows_source = sorted(travel_items, key=lambda item: item.get('travelDate') or '9999-99-99')[:3]
  trip_rows = []
  row_icons = ['building', 'handshake', 'event']
  for idx, trip in enumerate(trip_rows_source):
    dates = format_date_short(trip.get('travelDate'))
    if trip.get('returnDate'):
      dates = f"{dates} - {format_date_short(trip.get('returnDate'))}"
    trip_rows.append(
      {
        'id': trip.get('id'),
        'destination': trip.get('toCity') or 'TBD',
        'subtitle': trip.get('projectCode') or 'Project',
        'dates': dates,
        'status': map_travel_status(str(trip.get('stage') or 'submitted')),
        'icon': row_icons[idx % len(row_icons)],
      }
    )

  summary_cards = [
    {
      'id': 'claims',
      'icon': 'documentDollar',
      'title': 'Pending Claims',
      'value': str(len(pending_claims)),
      'meta': 'waiting approval',
      'cta': 'Review Claims',
      'badgeText': 'Action Required' if pending_claims else 'Up to date',
      'badgeVariant': 'action' if pending_claims else 'upcoming',
    },
    {
      'id': 'leave',
      'icon': 'calendar',
      'title': 'Pending Leave Requests',
      'value': str(len(pending_leaves)),
      'meta': 'waiting supervisor',
      'cta': 'Review Leaves',
      'badgeText': 'Action Required' if pending_leaves else 'Up to date',
      'badgeVariant': 'action' if pending_leaves else 'upcoming',
    },
    {
      'id': 'trip',
      'icon': 'airplane',
      'title': 'Next Business Trip',
      'value': next_trip.get('toCity') if next_trip else 'No trips planned',
      'meta': (
        f"{format_date_short(next_trip.get('travelDate'))} - {format_date_long(next_trip.get('returnDate'))}"
        if next_trip and next_trip.get('returnDate')
        else format_date_long(next_trip.get('travelDate')) if next_trip else 'Add a travel request'
      ),
      'cta': 'View Itinerary',
      'badgeText': 'Upcoming',
      'badgeVariant': 'upcoming',
    },
  ]

  latest_news_items = list(
    db.company_news.find({'isArchived': {'$ne': True}, 'isDeleted': {'$ne': True}}, {'_id': 0}).sort('postedAt', -1).limit(5)
  )
  latest_document_items_source = list(
    db.document_library_documents.find({'isDeleted': {'$ne': True}}, {'_id': 0, 'id': 1, 'title': 1, 'categoryName': 1, 'latestVersion': 1, 'updatedAt': 1})
    .sort('updatedAt', -1)
    .limit(5)
  )
  latest_document_items = [
    {
      'id': item.get('id'),
      'title': item.get('title') or 'Untitled document',
      'category': item.get('categoryName') or 'General',
      'version': int(item.get('latestVersion') or 1),
      'updatedAt': item.get('updatedAt') or now_iso(),
    }
    for item in latest_document_items_source
    if item.get('id')
  ]
  latest_event_items_source = list(
    db.events.find({'isDeleted': {'$ne': True}}, {'_id': 0, 'id': 1, 'title': 1, 'createdBy': 1, 'createdAt': 1, 'media': 1})
    .sort('createdAt', -1)
    .limit(5)
  )
  latest_event_items = [
    {
      'id': item.get('id'),
      'title': item.get('title') or 'Untitled event',
      'createdBy': item.get('createdBy') or 'Admin',
      'createdAt': item.get('createdAt') or now_iso(),
      'mediaCount': len(item.get('media') or []),
    }
    for item in latest_event_items_source
    if item.get('id')
  ]
  if not latest_news_items:
    latest_news_items = [base_doc.get('latestNewsItem') or {'id': 'news-1', 'category': 'Culture', 'title': 'Company Updates'}]
  sidebar_sections = base_doc.get('sidebarSections') or []

  def normalize_sidebar_item(item: dict):
    raw_id = str(item.get('id') or '').strip().lower()
    raw_label = str(item.get('label') or '').strip().lower()

    if raw_id in {'documents', 'document-library'} or raw_label in {'documents', 'document library'}:
      item['id'] = 'document-library'
      item['label'] = 'Document Library'
      item['icon'] = 'folder'
      return

    if raw_id in {'event', 'events'} or raw_label in {'event', 'events'}:
      item['id'] = 'events'
      item['label'] = 'Events'
      item['icon'] = 'event'
      return

    if raw_id == 'notification-preferences' or raw_label == 'notification preferences':
      item['id'] = 'preferences'
      item['label'] = 'Preferences'
      item['icon'] = 'bell'
      return

    if raw_id == 'preferences':
      item['icon'] = 'bell'
  for section in sidebar_sections:
    items = section.get('items') or []
    for item in items:
      normalize_sidebar_item(item)

  has_social = any(item.get('id') == 'orbit-chirp' for section in sidebar_sections for item in section.get('items', []))
  if not has_social:
    main_section = next((section for section in sidebar_sections if section.get('id') == 'main'), None)
    if main_section is None:
      sidebar_sections.insert(0, {'id': 'main', 'label': 'MAIN', 'items': []})
      main_section = sidebar_sections[0]
    main_section.setdefault('items', []).append({'id': 'orbit-chirp', 'label': 'OrbitChirp', 'icon': 'news'})

  has_events = any(item.get('id') == 'events' for section in sidebar_sections for item in section.get('items', []))
  if not has_events:
    main_section = next((section for section in sidebar_sections if section.get('id') == 'main'), None)
    if main_section is None:
      sidebar_sections.insert(0, {'id': 'main', 'label': 'MAIN', 'items': []})
      main_section = sidebar_sections[0]
    main_section.setdefault('items', []).append({'id': 'events', 'label': 'Events', 'icon': 'event'})

  has_preferences = any(item.get('id') == 'preferences' for section in sidebar_sections for item in section.get('items', []))
  if not has_preferences:
    support_section = next((section for section in sidebar_sections if section.get('id') == 'support'), None)
    if support_section is None:
      sidebar_sections.append({'id': 'support', 'label': 'SUPPORT', 'items': []})
      support_section = sidebar_sections[-1]
    settings_index = next((index for index, item in enumerate(support_section.get('items', [])) if item.get('id') == 'settings'), None)
    new_item = {'id': 'preferences', 'label': 'Preferences', 'icon': 'bell'}
    if settings_index is None:
      support_section.setdefault('items', []).append(new_item)
    else:
      support_section.setdefault('items', []).insert(settings_index, new_item)

  return {
    'sidebarSections': sidebar_sections,
    'profileData': {'name': actor['name'], 'role': role_label(actor['role'])},
    'summaryCards': summary_cards,
    'tripRows': trip_rows,
    'latestNewsItems': latest_news_items,
    'latestDocuments': latest_document_items,
    'latestEvents': latest_event_items,
    'claimSummary': claim_summary,
    'claimEntries': claim_entries,
    'leaveSummary': leave_summary,
    'leaveEntries': leave_entries,
    'greetingData': {
      'heading': f"Good Morning, {actor['name'].split(' ')[0]}!",
      'subheading': "Here's what's happening at the company today.",
      'dateLabel': format_date_long(today.isoformat()),
    },
  }


@app.get('/api/travel/requests')
def travel_requests():
  items = list(db.travel_requests.find({}, {'_id': 0}).sort('updatedAt', -1))
  return items


@app.get('/api/geo/cities')
def geo_cities(query: str | None = Query(default=None), q: str | None = Query(default=None), limit: int = Query(default=20)):  # noqa: B008
  return {'cities': search_cities(query or q, limit)}


@app.get('/api/claims')
def claims(request: Request):
  actor = get_actor(request)

  if actor['role'] in {'admin', 'super_admin'}:
    query = {}
  elif actor['role'] == 'supervisor':
    query = {'$or': [{'supervisorEmail': actor['email']}, {'requesterEmail': actor['email']}]}
  else:
    query = {'requesterEmail': actor['email']}

  items = list(db.claims.find(query, {'_id': 0}).sort('updatedAt', -1))
  return items


@app.get('/api/leaves')
def leaves(request: Request):
  actor = get_actor(request)

  if actor['role'] in {'admin', 'super_admin'}:
    query = {}
  elif actor['role'] == 'supervisor':
    query = {'$or': [{'supervisorEmail': actor['email']}, {'requesterEmail': actor['email']}]}
  else:
    query = {'requesterEmail': actor['email']}

  items = list(db.leave_requests.find(query, {'_id': 0}).sort('updatedAt', -1))
  return items


@app.get('/api/news')
def news(request: Request, status: str = Query(default='active'), includeArchived: bool = Query(default=False)):  # noqa: B008
  actor = get_actor(request)
  status_value = normalize_item(status).lower()
  if includeArchived and status_value == 'active':
    status_value = 'all'

  if status_value not in {'active', 'archived', 'deleted', 'all'}:
    raise HTTPException(status_code=400, detail={'message': 'status must be active, archived, deleted, or all.'})

  if status_value in {'archived', 'deleted', 'all'}:
    require_news_moderator(actor)

  if status_value == 'active':
    query = {'isArchived': {'$ne': True}, 'isDeleted': {'$ne': True}}
  elif status_value == 'archived':
    query = {'isArchived': True, 'isDeleted': {'$ne': True}}
  elif status_value == 'deleted':
    query = {'isDeleted': True}
  else:
    query = {}

  items = list(db.company_news.find(query, {'_id': 0}).sort('postedAt', -1))
  return items


@app.get('/api/events')
def events(request: Request, limit: int = Query(default=50, ge=1, le=200)):  # noqa: B008
  _actor = get_actor(request)
  items = list(db.events.find({'isDeleted': {'$ne': True}}, {'_id': 0}).sort('createdAt', -1).limit(limit))
  return items


@app.post('/api/events', status_code=201)
async def create_event(
  request: Request,
  title: str = Form(...),  # noqa: B008
  description: str = Form(default=''),  # noqa: B008
  category: str = Form(default='Socials'),  # noqa: B008
  startsAt: str | None = Form(default=None),  # noqa: N803, B008
  endsAt: str | None = Form(default=None),  # noqa: N803, B008
  location: str | None = Form(default=None),  # noqa: B008
  meetingLink: str | None = Form(default=None),  # noqa: N803, B008
  notifyAll: str | None = Form(default='true'),  # noqa: N803, B008
  mediaFiles: list[UploadFile] = File(default=[]),  # noqa: N803, B008
):
  actor = get_actor(request)
  require_admin(actor)

  normalized_title = normalize_item(title)
  normalized_description = sanitize_rich_html(description or '')
  normalized_category = normalize_item(category) or 'Socials'
  normalized_starts_at = normalize_item(startsAt)
  normalized_ends_at = normalize_item(endsAt)
  normalized_location = normalize_item(location)
  normalized_meeting_link = normalize_item(meetingLink)
  should_notify_all = str(notifyAll or 'true').strip().lower() in {'1', 'true', 'yes', 'on'}
  if not normalized_title:
    raise HTTPException(status_code=400, detail={'message': 'Event title is required.'})

  media_items = []
  for media in mediaFiles:
    if not media or not media.filename:
      continue
    content_type = media.content_type or mimetypes.guess_type(media.filename)[0] or ''
    if not (content_type.startswith('image/') or content_type.startswith('video/')):
      raise HTTPException(status_code=400, detail={'message': 'Only image and video files are supported for events.'})
    safe_name = f"event-{uuid.uuid4().hex}{Path(media.filename).suffix}"
    target_path = UPLOADS_DIR / safe_name
    target_path.write_bytes(await media.read())
    media_items.append(
      {
        'id': f"EM-{uuid.uuid4().hex[:10]}",
        'url': str(request.base_url).rstrip('/') + f"/uploads/{safe_name}",
        'type': content_type,
        'name': media.filename,
      }
    )

  event_id = f"EVT-{next_counter('event')}"
  now = now_iso()
  document = {
    'id': event_id,
    'title': normalized_title,
    'description': normalized_description,
    'category': normalized_category,
    'startsAt': normalized_starts_at,
    'endsAt': normalized_ends_at,
    'location': normalized_location,
    'meetingLink': normalized_meeting_link,
    'notifyAll': should_notify_all,
    'media': media_items,
    'createdBy': actor['name'],
    'createdByEmail': actor['email'],
    'createdAt': now,
    'updatedAt': now,
    'isDeleted': False,
  }
  db.events.insert_one(document)
  if should_notify_all:
    create_system_notification(
      'news',
      'events',
      event_id,
      f"New event: {normalized_title}",
      f"{actor['name']} published a new event.",
    )
  return strip_mongo_id(document)


@app.get('/api/notifications')
def notifications(
  request: Request,
  background_tasks: BackgroundTasks,
  limit: int = Query(default=20, ge=1, le=100),
):  # noqa: B008
  actor = get_actor(request)
  items: list[dict] = []
  preferences = get_notification_preferences_for_email(actor['email'])
  in_app_limit = max(1, min(100, int(preferences.get('inAppLimit') or 20)))
  effective_limit = max(1, min(limit, in_app_limit))

  def in_app_enabled(category: str) -> bool:
    global_enabled = bool(preferences.get('all', {}).get('inApp', True))
    category_enabled = bool(preferences.get(category, {}).get('inApp', True))
    return global_enabled and category_enabled

  if actor['role'] in {'admin', 'super_admin'}:
    travel_query = {'stage': {'$in': ['submitted', 'more_options_requested', 'supervisor_approved']}}
    claims_query = {'stage': 'supervisor_approved'}
    leaves_query = {}
  elif actor['role'] == 'supervisor':
    travel_query = {'$or': [{'requesterEmail': actor['email']}, {'supervisorEmail': actor['email']}]}
    claims_query = {'$or': [{'requesterEmail': actor['email']}, {'supervisorEmail': actor['email']}]}
    leaves_query = {'$or': [{'requesterEmail': actor['email']}, {'supervisorEmail': actor['email']}]}
  else:
    travel_query = {'requesterEmail': actor['email']}
    claims_query = {'requesterEmail': actor['email']}
    leaves_query = {'requesterEmail': actor['email']}

  for travel in db.travel_requests.find(travel_query, {'_id': 0}).sort('updatedAt', -1):
    stage = str(travel.get('stage') or '')
    if stage == 'options_provided' and travel.get('requesterEmail') == actor['email']:
      if in_app_enabled('travel'):
        items.append(
        build_notification(
          'travel',
          'travel',
          f"Choose option for {travel.get('id')}",
          f"Options shared for {travel.get('fromCity')} to {travel.get('toCity')}.",
          travel.get('updatedAt'),
          travel.get('id'),
          'high',
        )
        )
    elif stage == 'submitted' and actor['role'] in {'admin', 'super_admin'}:
      if in_app_enabled('travel'):
        items.append(
        build_notification(
          'travel',
          'travel',
          f"New travel request {travel.get('id')}",
          f"{travel.get('requesterName')} submitted request to {travel.get('toCity')}.",
          travel.get('updatedAt'),
          travel.get('id'),
          'high',
        )
        )
    elif stage == 'employee_selected' and actor['email'] == travel.get('supervisorEmail'):
      if in_app_enabled('travel'):
        items.append(
        build_notification(
          'travel',
          'travel',
          f"Supervisor approval needed for {travel.get('id')}",
          f"{travel.get('requesterName')} selected an option. Approval pending.",
          travel.get('updatedAt'),
          travel.get('id'),
          'high',
        )
        )
    elif stage == 'supervisor_approved' and actor['role'] in {'admin', 'super_admin'}:
      if in_app_enabled('travel'):
        items.append(
        build_notification(
          'travel',
          'travel',
          f"Book ticket for {travel.get('id')}",
          f"Supervisor approved. Ticket upload is pending.",
          travel.get('updatedAt'),
          travel.get('id'),
          'high',
        )
        )

  for claim in db.claims.find(claims_query, {'_id': 0}).sort('updatedAt', -1):
    stage = str(claim.get('stage') or '')
    if stage == 'submitted' and actor['email'] == claim.get('supervisorEmail'):
      if in_app_enabled('claims'):
        items.append(
        build_notification(
          'claims',
          'claims',
          f"Claim approval pending {claim.get('id')}",
          f"{claim.get('requesterName')} submitted {claim.get('expenseType')} claim.",
          claim.get('updatedAt'),
          claim.get('id'),
          'high',
        )
        )
    elif stage == 'supervisor_approved' and actor['role'] in {'admin', 'super_admin'}:
      if in_app_enabled('claims'):
        items.append(
        build_notification(
          'claims',
          'claims',
          f"Reimbursement pending {claim.get('id')}",
          f"Claim approved by supervisor and waiting admin settlement.",
          claim.get('updatedAt'),
          claim.get('id'),
          'high',
        )
        )
    elif stage == 'reimbursed' and claim.get('requesterEmail') == actor['email']:
      if in_app_enabled('claims'):
        items.append(
        build_notification(
          'claims',
          'claims',
          f"Claim reimbursed {claim.get('id')}",
          f"Amount {format_money(float(claim.get('amount') or 0), claim.get('currency') or 'USD')} settled.",
          claim.get('updatedAt'),
          claim.get('id'),
        )
        )

  for leave in db.leave_requests.find(leaves_query, {'_id': 0}).sort('updatedAt', -1):
    stage = str(leave.get('stage') or '')
    if stage == 'submitted' and actor['email'] == leave.get('supervisorEmail'):
      if in_app_enabled('leave'):
        items.append(
        build_notification(
          'leave',
          'leave',
          f"Leave approval pending {leave.get('id')}",
          f"{leave.get('requesterName')} requested {leave.get('requestKind')}.",
          leave.get('updatedAt'),
          leave.get('id'),
          'high',
        )
        )
    elif stage in {'approved', 'rejected'} and leave.get('requesterEmail') == actor['email']:
      if in_app_enabled('leave'):
        items.append(
        build_notification(
          'leave',
          'leave',
          f"Leave request {stage} {leave.get('id')}",
          f"Supervisor decision is available for your leave request.",
          leave.get('updatedAt'),
          leave.get('id'),
        )
        )

  if in_app_enabled('news'):
    news_items = list(
      db.company_news.find({'isArchived': {'$ne': True}, 'isDeleted': {'$ne': True}}, {'_id': 0}).sort('postedAt', -1).limit(max(20, in_app_limit))
    )
    for item in news_items:
      items.append(
        build_notification(
          'news',
          'news',
          item.get('title') or 'Company news update',
          f"{item.get('category') or 'General'} update posted by {item.get('postedBy') or 'Admin'}.",
          item.get('postedAt'),
          item.get('id'),
        )
      )

  if in_app_enabled('chirps'):
    ensure_general_subscription(actor['email'])
    subscribed_ids = [
      item.get('feedId')
      for item in db.social_subscriptions.find({'email': actor['email']}, {'_id': 0, 'feedId': 1})
      if item.get('feedId')
    ]
    chirp_posts = list(
      db.social_posts.find(
        {
          'feedId': {'$in': subscribed_ids},
          'postedByEmail': {'$ne': actor['email']},
          'postType': {'$ne': 'reply'},
          'isDeleted': {'$ne': True},
        },
        {'_id': 0, 'id': 1, 'createdAt': 1},
      )
      .sort('createdAt', -1)
      .limit(40)
    )
    chirp_count = len(chirp_posts)
    if chirp_count > 0:
      latest = chirp_posts[0]
      items.append(
        build_notification(
          'chirps',
          'orbit-chirp',
          f"{chirp_count} new chirps",
          'New posts are available in your subscribed feeds.',
          latest.get('createdAt'),
          latest.get('id'),
          'high' if chirp_count >= 5 else 'normal',
        )
      )

  if in_app_enabled('documents'):
    document_notifications = list(
      db.system_notifications.find(
        {
          'workspace': 'document-library',
          '$or': [{'recipientEmail': None}, {'recipientEmail': actor['email']}],
        },
        {'_id': 0},
      )
      .sort('createdAt', -1)
      .limit(max(30, in_app_limit))
    )
    items.extend(document_notifications)

  if in_app_enabled('news'):
    event_notifications = list(
      db.system_notifications.find(
        {
          'workspace': 'events',
          '$or': [{'recipientEmail': None}, {'recipientEmail': actor['email']}],
        },
        {'_id': 0},
      )
      .sort('createdAt', -1)
      .limit(max(20, in_app_limit))
    )
    items.extend(event_notifications)

  items.sort(key=lambda entry: parse_iso_timestamp(entry.get('createdAt')), reverse=True)
  final_items = items[:effective_limit]
  background_tasks.add_task(safe_dispatch_notification_channels, actor, final_items, preferences)
  return {'items': final_items}


@app.get('/api/social/feeds')
def social_feeds(request: Request):
  actor = get_actor(request)
  ensure_general_subscription(actor['email'])

  subscribed_ids = {
    item.get('feedId')
    for item in db.social_subscriptions.find({'email': actor['email']}, {'_id': 0, 'feedId': 1})
    if item.get('feedId')
  }
  all_feeds = list(db.social_feeds.find({}, {'_id': 0}))
  all_feeds.sort(key=lambda item: (not bool(item.get('isGeneral')), (item.get('name') or '').lower()))

  return [
    {
      **feed,
      'subscribedByMe': feed.get('id') in subscribed_ids or bool(feed.get('isGeneral')),
      'subscriberCount': db.social_subscriptions.count_documents({'feedId': feed.get('id')}),
      'postCount': db.social_posts.count_documents({'feedId': feed.get('id')}),
    }
    for feed in all_feeds
  ]


@app.post('/api/social/feeds', status_code=201)
def create_social_feed(request: Request, payload: dict = Body(default={})):  # noqa: B008
  actor = get_actor(request)
  name = normalize_item(payload.get('name'))
  description = normalize_item(payload.get('description'))
  if not name:
    raise HTTPException(status_code=400, detail={'message': 'Feed name is required.'})
  if len(name) > 40:
    raise HTTPException(status_code=400, detail={'message': 'Feed name must be 40 characters or less.'})

  existing = db.social_feeds.find_one({'name': {'$regex': f'^{re.escape(name)}$', '$options': 'i'}})
  if existing:
    raise HTTPException(status_code=409, detail={'message': 'Feed with this name already exists.'})

  feed_id = f"FEED-{next_counter('social_feed')}"
  now = now_iso()
  document = {
    'id': feed_id,
    'name': name,
    'description': description,
    'isGeneral': False,
    'createdByEmail': actor['email'],
    'createdByName': actor['name'],
    'createdAt': now,
    'updatedAt': now,
  }
  db.social_feeds.insert_one(document)
  db.social_subscriptions.update_one(
    {'email': actor['email'], 'feedId': feed_id},
    {'$setOnInsert': {'email': actor['email'], 'feedId': feed_id, 'createdAt': now}},
    upsert=True,
  )
  return {**strip_mongo_id(document), 'subscribedByMe': True, 'subscriberCount': 1, 'postCount': 0}


@app.post('/api/social/feeds/{feed_id}/subscribe')
def subscribe_social_feed(request: Request, feed_id: str):
  actor = get_actor(request)
  ensure_general_subscription(actor['email'])
  feed = db.social_feeds.find_one({'id': feed_id}, {'_id': 0})
  if not feed:
    raise HTTPException(status_code=404, detail={'message': 'Feed not found.'})

  db.social_subscriptions.update_one(
    {'email': actor['email'], 'feedId': feed_id},
    {'$setOnInsert': {'email': actor['email'], 'feedId': feed_id, 'createdAt': now_iso()}},
    upsert=True,
  )
  return {'ok': True}


@app.post('/api/social/feeds/{feed_id}/unsubscribe')
def unsubscribe_social_feed(request: Request, feed_id: str):
  actor = get_actor(request)
  feed = db.social_feeds.find_one({'id': feed_id}, {'_id': 0})
  if not feed:
    raise HTTPException(status_code=404, detail={'message': 'Feed not found.'})
  if feed.get('isGeneral'):
    raise HTTPException(status_code=409, detail={'message': 'General feed is mandatory and cannot be unsubscribed.'})

  db.social_subscriptions.delete_one({'email': actor['email'], 'feedId': feed_id})
  return {'ok': True}


@app.get('/api/social/timeline')
def social_timeline(
  request: Request,
  feedId: str | None = Query(default=None),  # noqa: N803, B008
  q: str | None = Query(default=None),  # noqa: B008
  limit: int = Query(default=50, ge=1, le=100),  # noqa: B008
):
  actor = get_actor(request)
  ensure_general_subscription(actor['email'])
  subscriptions = list(db.social_subscriptions.find({'email': actor['email']}, {'_id': 0, 'feedId': 1}))
  subscribed_ids = [item.get('feedId') for item in subscriptions if item.get('feedId')]

  if feedId:
    if feedId not in subscribed_ids:
      feed = db.social_feeds.find_one({'id': feedId}, {'_id': 0})
      if not feed:
        raise HTTPException(status_code=404, detail={'message': 'Feed not found.'})
      if not feed.get('isGeneral'):
        raise HTTPException(status_code=403, detail={'message': 'Subscribe to the feed to view posts.'})
    query = {'feedId': feedId}
  else:
    query = {'feedId': {'$in': subscribed_ids}}

  query['postType'] = {'$ne': 'reply'}
  query['isDeleted'] = {'$ne': True}
  if q and q.strip():
    query['text'] = {'$regex': re.escape(q.strip()), '$options': 'i'}

  posts = list(db.social_posts.find(query, {'_id': 0}).sort('createdAt', -1).limit(limit))
  feed_map = {feed.get('id'): feed.get('name') for feed in db.social_feeds.find({}, {'_id': 0, 'id': 1, 'name': 1})}
  for post in posts:
    post['feedName'] = feed_map.get(post.get('feedId')) or 'Unknown Feed'
  return enrich_social_posts(actor, posts)


@app.post('/api/social/posts', status_code=201)
async def create_social_post(
  request: Request,
  feedId: str = Form(...),  # noqa: N803, B008
  text: str = Form(...),  # noqa: B008
  quotePostId: str | None = Form(default=None),  # noqa: N803, B008
  mediaFile: UploadFile | None = File(default=None),  # noqa: N803
):
  actor = get_actor(request)
  ensure_general_subscription(actor['email'])

  normalized_text = normalize_item(text)
  if not normalized_text:
    raise HTTPException(status_code=400, detail={'message': 'Post text is required.'})
  if len(normalized_text) > 140:
    raise HTTPException(status_code=400, detail={'message': 'Post text must be 140 characters or less.'})

  feed = db.social_feeds.find_one({'id': feedId}, {'_id': 0})
  if not feed:
    raise HTTPException(status_code=404, detail={'message': 'Feed not found.'})

  subscribed = db.social_subscriptions.find_one({'email': actor['email'], 'feedId': feedId})
  if not subscribed and not feed.get('isGeneral'):
    raise HTTPException(status_code=403, detail={'message': 'Subscribe to the feed before posting.'})

  normalized_quote_post_id = normalize_item(quotePostId)
  quote_post = None
  if normalized_quote_post_id:
    quote_post = db.social_posts.find_one({'id': normalized_quote_post_id, 'isDeleted': {'$ne': True}}, {'_id': 0})
    if not quote_post:
      raise HTTPException(status_code=404, detail={'message': 'Quoted post not found.'})

  media_url = None
  media_type = None
  media_name = None
  if mediaFile and mediaFile.filename:
    content_type = mediaFile.content_type or mimetypes.guess_type(mediaFile.filename)[0] or ''
    if not (content_type.startswith('image/') or content_type.startswith('video/')):
      raise HTTPException(status_code=400, detail={'message': 'Only image and video attachments are supported.'})
    suffix = Path(mediaFile.filename).suffix
    safe_name = f"chirp-{uuid.uuid4().hex}{suffix}"
    target_path = UPLOADS_DIR / safe_name
    file_content = await mediaFile.read()
    target_path.write_bytes(file_content)
    media_url = str(request.base_url).rstrip('/') + f"/uploads/{safe_name}"
    media_type = content_type
    media_name = mediaFile.filename

  post_id = f"PST-{next_counter('social_post')}"
  now = now_iso()
  mentions = extract_mentioned_emails(normalized_text)
  document = {
    'id': post_id,
    'feedId': feedId,
    'feedName': feed.get('name') or 'Feed',
    'text': normalized_text,
    'mediaUrl': media_url,
    'mediaType': media_type,
    'mediaName': media_name,
    'postedByEmail': actor['email'],
    'postedByName': actor['name'],
    'postType': 'quote' if quote_post else 'post',
    'quotePostId': quote_post.get('id') if quote_post else None,
    'parentPostId': None,
    'mentionedEmails': mentions,
    'isDeleted': False,
    'createdAt': now,
    'updatedAt': now,
  }
  db.social_posts.insert_one(document)
  return enrich_social_posts(actor, [strip_mongo_id(document)])[0]


@app.get('/api/social/hot')
def social_hot(request: Request, limit: int = Query(default=10, ge=1, le=25)):  # noqa: B008
  actor = get_actor(request)
  ensure_general_subscription(actor['email'])
  subscriptions = list(db.social_subscriptions.find({'email': actor['email']}, {'_id': 0, 'feedId': 1}))
  subscribed_ids = [item.get('feedId') for item in subscriptions if item.get('feedId')]
  posts = list(
    db.social_posts.find(
      {'feedId': {'$in': subscribed_ids}, 'postType': {'$ne': 'reply'}, 'isDeleted': {'$ne': True}},
      {'_id': 0},
    ).sort('createdAt', -1).limit(120)
  )

  feed_map = {feed.get('id'): feed.get('name') for feed in db.social_feeds.find({}, {'_id': 0, 'id': 1, 'name': 1})}
  scored = []
  for post in posts:
    post_id = post.get('id')
    likes_count = db.social_post_likes.count_documents({'postId': post_id})
    replies_count = db.social_posts.count_documents({'parentPostId': post_id, 'postType': 'reply'})
    quotes_count = db.social_posts.count_documents({'quotePostId': post_id, 'postType': 'quote'})
    post['feedName'] = feed_map.get(post.get('feedId')) or 'Unknown Feed'
    score = likes_count + (replies_count * 2) + (quotes_count * 3)
    scored.append((score, parse_iso_timestamp(post.get('createdAt')), post))

  scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
  ranked_posts = [item[2] for item in scored[:limit]]
  return enrich_social_posts(actor, ranked_posts)


@app.get('/api/social/mentions')
def social_mentions(request: Request, q: str = Query(default=''), limit: int = Query(default=8, ge=1, le=20)):  # noqa: B008
  get_actor(request)
  text = normalize_item(q).lower()
  if len(text) < 1:
    return []
  results = []
  for employee in db.employees.find({}, {'_id': 0, 'email': 1, 'name': 1, 'role': 1}):
    email = normalize_email(employee.get('email'))
    name = normalize_item(employee.get('name'))
    handle = social_handle_from_email(email)
    haystacks = [email.lower(), name.lower(), handle.lower()]
    if any(text in value for value in haystacks):
      results.append({'email': email, 'name': name, 'handle': handle, 'role': employee.get('role') or 'employee'})
  results.sort(key=lambda item: (not item['handle'].startswith(text), item['handle']))
  return results[:limit]


@app.post('/api/social/posts/{post_id}/like')
def toggle_social_post_like(request: Request, post_id: str):
  actor = get_actor(request)
  post = db.social_posts.find_one({'id': post_id, 'isDeleted': {'$ne': True}}, {'_id': 0})
  if not post:
    raise HTTPException(status_code=404, detail={'message': 'Post not found.'})

  existing = db.social_post_likes.find_one({'postId': post_id, 'email': actor['email']})
  liked = False
  if existing:
    db.social_post_likes.delete_one({'postId': post_id, 'email': actor['email']})
  else:
    db.social_post_likes.insert_one({'postId': post_id, 'email': actor['email'], 'createdAt': now_iso()})
    liked = True

  likes_count = db.social_post_likes.count_documents({'postId': post_id})
  return {'ok': True, 'likedByMe': liked, 'likesCount': likes_count}


@app.post('/api/social/posts/{post_id}/reply', status_code=201)
def create_social_reply(request: Request, post_id: str, payload: dict = Body(default={})):  # noqa: B008
  actor = get_actor(request)
  target_post = db.social_posts.find_one({'id': post_id, 'isDeleted': {'$ne': True}}, {'_id': 0})
  if not target_post:
    raise HTTPException(status_code=404, detail={'message': 'Target post not found.'})

  text = normalize_item(payload.get('text'))
  if not text:
    raise HTTPException(status_code=400, detail={'message': 'Reply text is required.'})
  if len(text) > 140:
    raise HTTPException(status_code=400, detail={'message': 'Reply text must be 140 characters or less.'})

  feed_id = target_post.get('feedId')
  feed = db.social_feeds.find_one({'id': feed_id}, {'_id': 0})
  if not feed:
    raise HTTPException(status_code=404, detail={'message': 'Feed not found.'})
  subscribed = db.social_subscriptions.find_one({'email': actor['email'], 'feedId': feed_id})
  if not subscribed and not feed.get('isGeneral'):
    raise HTTPException(status_code=403, detail={'message': 'Subscribe to the feed before replying.'})

  post_doc = {
    'id': f"PST-{next_counter('social_post')}",
    'feedId': feed_id,
    'feedName': feed.get('name') or 'Feed',
    'text': text,
    'mediaUrl': None,
    'mediaType': None,
    'mediaName': None,
    'postedByEmail': actor['email'],
    'postedByName': actor['name'],
    'postType': 'reply',
    'quotePostId': None,
    'parentPostId': target_post.get('id'),
    'mentionedEmails': extract_mentioned_emails(text),
    'isDeleted': False,
    'createdAt': now_iso(),
    'updatedAt': now_iso(),
  }
  db.social_posts.insert_one(post_doc)
  return enrich_social_posts(actor, [post_doc])[0]


@app.delete('/api/social/posts/{post_id}')
def delete_social_post(request: Request, post_id: str):
  actor = get_actor(request)
  post = db.social_posts.find_one({'id': post_id, 'isDeleted': {'$ne': True}}, {'_id': 0})
  if not post:
    raise HTTPException(status_code=404, detail={'message': 'Post not found.'})

  allowed = actor['role'] in {'admin', 'super_admin'} or post.get('postedByEmail') == actor['email']
  if not allowed:
    raise HTTPException(status_code=403, detail={'message': 'Only author/admin can delete this post.'})

  db.social_posts.update_one({'id': post_id}, {'$set': {'isDeleted': True, 'updatedAt': now_iso()}})
  return {'ok': True}


@app.post('/api/news', status_code=201)
async def create_news(
  request: Request,
  title: str | None = Form(default=None),
  category: str | None = Form(default=None),
  content: str | None = Form(default=None),
  mediaFile: UploadFile | None = File(default=None),  # noqa: N803
):
  actor = get_actor(request)
  require_news_moderator(actor)

  if not title and 'application/json' in str(request.headers.get('content-type', '')).lower():
    payload = await request.json()
    title = normalize_item(payload.get('title'))
    category = normalize_item(payload.get('category'))
    content = sanitize_rich_html(payload.get('content'))
  else:
    title = normalize_item(title)
    category = normalize_item(category)
    content = sanitize_rich_html(content or '')

  category = category or 'General'

  if not title or not content:
    raise HTTPException(status_code=400, detail={'message': 'title and content are required.'})

  settings = get_settings()
  configured_categories = settings.get('newsCategories', [])
  if configured_categories and category not in configured_categories:
    raise HTTPException(status_code=400, detail={'message': 'Category must be configured in settings.'})

  media_url = None
  media_type = None
  media_name = None
  if mediaFile and mediaFile.filename:
    suffix = Path(mediaFile.filename).suffix
    safe_name = f"news-{uuid.uuid4().hex}{suffix}"
    target_path = UPLOADS_DIR / safe_name
    file_content = await mediaFile.read()
    target_path.write_bytes(file_content)
    media_url = str(request.base_url).rstrip('/') + f"/uploads/{safe_name}"
    media_type = mediaFile.content_type or mimetypes.guess_type(mediaFile.filename)[0] or 'application/octet-stream'
    media_name = mediaFile.filename

  news_id = f"NEWS-{next_counter('news')}"
  now = now_iso()
  document = {
    'id': news_id,
    'category': category,
    'title': title,
    'content': content,
    'mediaUrl': media_url,
    'mediaType': media_type,
    'mediaName': media_name,
    'postedBy': actor['name'],
    'postedAt': now,
    'isArchived': False,
    'archivedAt': None,
    'archivedBy': None,
    'isDeleted': False,
    'deletedAt': None,
    'deletedBy': None,
    'createdAt': now,
    'updatedAt': now,
  }
  db.company_news.insert_one(document)
  return strip_mongo_id(document)


@app.put('/api/news/{news_id}')
async def update_news(
  request: Request,
  news_id: str,
  title: str | None = Form(default=None),
  category: str | None = Form(default=None),
  content: str | None = Form(default=None),
  mediaFile: UploadFile | None = File(default=None),  # noqa: N803
):
  actor = get_actor(request)
  require_admin(actor)

  existing = db.company_news.find_one({'id': news_id})
  if not existing:
    raise HTTPException(status_code=404, detail={'message': 'News article not found.'})
  if existing.get('isDeleted'):
    raise HTTPException(status_code=409, detail={'message': 'Deleted article cannot be edited.'})

  if not title and 'application/json' in str(request.headers.get('content-type', '')).lower():
    payload = await request.json()
    title = normalize_item(payload.get('title'))
    category = normalize_item(payload.get('category'))
    content = sanitize_rich_html(payload.get('content'))
  else:
    title = normalize_item(title)
    category = normalize_item(category)
    content = sanitize_rich_html(content or '')

  settings = get_settings()
  configured_categories = settings.get('newsCategories', [])
  if category and configured_categories and category not in configured_categories:
    raise HTTPException(status_code=400, detail={'message': 'Category must be configured in settings.'})

  update_doc = {'updatedAt': now_iso()}
  if title:
    update_doc['title'] = title
  if category:
    update_doc['category'] = category
  if content:
    update_doc['content'] = content

  if mediaFile and mediaFile.filename:
    suffix = Path(mediaFile.filename).suffix
    safe_name = f"news-{uuid.uuid4().hex}{suffix}"
    target_path = UPLOADS_DIR / safe_name
    file_content = await mediaFile.read()
    target_path.write_bytes(file_content)
    update_doc['mediaUrl'] = str(request.base_url).rstrip('/') + f"/uploads/{safe_name}"
    update_doc['mediaType'] = mediaFile.content_type or mimetypes.guess_type(mediaFile.filename)[0] or 'application/octet-stream'
    update_doc['mediaName'] = mediaFile.filename

  db.company_news.update_one({'id': news_id}, {'$set': update_doc})
  return db.company_news.find_one({'id': news_id}, {'_id': 0})


@app.post('/api/news/{news_id}/archive')
def archive_news(request: Request, news_id: str):
  actor = get_actor(request)
  require_news_moderator(actor)

  existing = db.company_news.find_one({'id': news_id})
  if not existing:
    raise HTTPException(status_code=404, detail={'message': 'News article not found.'})
  if existing.get('isDeleted'):
    raise HTTPException(status_code=409, detail={'message': 'Deleted article cannot be archived.'})

  db.company_news.update_one(
    {'id': news_id},
    {'$set': {'isArchived': True, 'archivedAt': now_iso(), 'archivedBy': actor['name'], 'updatedAt': now_iso()}},
  )
  return db.company_news.find_one({'id': news_id}, {'_id': 0})


@app.post('/api/news/{news_id}/unarchive')
def unarchive_news(request: Request, news_id: str):
  actor = get_actor(request)
  require_news_moderator(actor)

  existing = db.company_news.find_one({'id': news_id})
  if not existing:
    raise HTTPException(status_code=404, detail={'message': 'News article not found.'})

  db.company_news.update_one(
    {'id': news_id},
    {'$set': {'isArchived': False, 'archivedAt': None, 'archivedBy': None, 'updatedAt': now_iso()}},
  )
  return db.company_news.find_one({'id': news_id}, {'_id': 0})


@app.post('/api/news/{news_id}/delete')
def delete_news(request: Request, news_id: str):
  actor = get_actor(request)
  require_news_moderator(actor)

  existing = db.company_news.find_one({'id': news_id}, {'_id': 0})
  if not existing:
    raise HTTPException(status_code=404, detail={'message': 'News article not found.'})

  db.company_news.update_one(
    {'id': news_id},
    {
      '$set': {
        'isDeleted': True,
        'deletedAt': now_iso(),
        'deletedBy': actor['name'],
        'isArchived': False,
        'updatedAt': now_iso(),
      }
    },
  )
  return db.company_news.find_one({'id': news_id}, {'_id': 0})


@app.post('/api/news/{news_id}/undelete')
def undelete_news(request: Request, news_id: str):
  actor = get_actor(request)
  require_news_moderator(actor)

  existing = db.company_news.find_one({'id': news_id})
  if not existing:
    raise HTTPException(status_code=404, detail={'message': 'News article not found.'})

  db.company_news.update_one(
    {'id': news_id},
    {
      '$set': {
        'isDeleted': False,
        'deletedAt': None,
        'deletedBy': None,
        'updatedAt': now_iso(),
      }
    },
  )
  return db.company_news.find_one({'id': news_id}, {'_id': 0})


@app.delete('/api/news/{news_id}')
def delete_news_legacy(request: Request, news_id: str):
  # Backward-compatible alias for clients still calling DELETE.
  return delete_news(request, news_id)


@app.post('/api/leaves', status_code=201)
def create_leave(request: Request, payload: dict = Body(default={})):  # noqa: B008
  actor = get_actor(request)
  requester = get_employee_by_email(actor['email'])
  if not requester:
    raise HTTPException(status_code=400, detail={'message': 'Requester must exist in employee directory.'})

  project_code = normalize_item(payload.get('projectCode')).upper()
  request_kind = normalize_item(payload.get('requestKind')).lower()
  leave_type = normalize_item(payload.get('leaveType'))
  from_date = normalize_item(payload.get('fromDate'))
  to_date = normalize_item(payload.get('toDate'))
  reason = normalize_item(payload.get('reason'))

  if not project_code or request_kind not in {'leave', 'work_from_home'} or not from_date or not to_date or not reason:
    raise HTTPException(status_code=400, detail={'message': 'Missing required leave request fields.'})

  project = get_project_by_code(project_code)
  if not project:
    raise HTTPException(status_code=400, detail={'message': 'Project not found in settings.'})

  total_days = leave_days_between(from_date, to_date)
  settings = get_settings()

  if request_kind == 'leave':
    if not leave_type:
      raise HTTPException(status_code=400, detail={'message': 'leaveType is required for leave request.'})
    leave_policy_map = {normalize_item(item.get('type')): int(item.get('annualQuota') or 0) for item in get_leave_policies(settings)}
    if leave_type not in leave_policy_map:
      raise HTTPException(status_code=400, detail={'message': 'leaveType must be configured in settings.'})

    current_year = parse_iso_date(from_date).year if parse_iso_date(from_date) else datetime.utcnow().year
    approved_leaves = list(
      db.leave_requests.find(
        {
          'requesterEmail': actor['email'],
          'requestKind': 'leave',
          'leaveType': leave_type,
          'stage': 'approved',
          'fromDate': {'$gte': f'{current_year}-01-01', '$lte': f'{current_year}-12-31'},
        },
        {'_id': 0, 'totalDays': 1},
      )
    )
    used_days = sum(int(item.get('totalDays') or 0) for item in approved_leaves)
    annual_quota = int(leave_policy_map.get(leave_type) or 0)
    if used_days + total_days > annual_quota:
      raise HTTPException(status_code=400, detail={'message': f'Request exceeds leave quota. Remaining: {max(annual_quota - used_days, 0)} days.'})
  else:
    leave_type = 'Work From Home'

  leave_id = f"LVR-{next_counter('leave_request')}"
  document = {
    'id': leave_id,
    'requesterEmail': actor['email'],
    'requesterName': requester.get('name') or actor['name'],
    'supervisorEmail': project['supervisorEmail'],
    'projectCode': project_code,
    'requestKind': request_kind,
    'leaveType': leave_type,
    'fromDate': from_date,
    'toDate': to_date,
    'totalDays': total_days,
    'reason': reason,
    'stage': 'submitted',
    'supervisorDecision': None,
    'createdAt': now_iso(),
    'updatedAt': now_iso(),
  }
  db.leave_requests.insert_one(document)
  return strip_mongo_id(document)


@app.post('/api/leaves/{leave_id}/supervisor-decision')
def leave_supervisor_decision(request: Request, leave_id: str, payload: dict = Body(default={})):  # noqa: B008
  actor = get_actor(request)
  leave_doc = db.leave_requests.find_one({'id': leave_id})
  if not leave_doc:
    raise HTTPException(status_code=404, detail={'message': 'Leave request not found.'})

  if leave_doc.get('stage') != 'submitted':
    raise HTTPException(status_code=409, detail={'message': 'Supervisor decision is allowed only for submitted requests.'})

  if actor['role'] not in {'supervisor', 'admin', 'super_admin'}:
    raise HTTPException(status_code=403, detail={'message': 'Only supervisor/admin can review leave requests.'})

  if actor['role'] == 'supervisor' and leave_doc.get('supervisorEmail') != actor['email']:
    raise HTTPException(status_code=403, detail={'message': 'You are not the assigned supervisor for this request.'})

  approved = bool(payload.get('approved'))
  comment = normalize_item(payload.get('comment'))
  stage = 'approved' if approved else 'rejected'

  decision = {
    'approved': approved,
    'comment': comment,
    'actedBy': payload.get('actedBy') or actor['name'],
    'actedAt': now_iso(),
  }

  db.leave_requests.update_one(
    {'id': leave_id},
    {'$set': {'stage': stage, 'supervisorDecision': decision, 'updatedAt': now_iso()}},
  )
  return db.leave_requests.find_one({'id': leave_id}, {'_id': 0})


@app.post('/api/claims', status_code=201)
def create_claim(request: Request, payload: dict = Body(default={})):  # noqa: B008
  actor = get_actor(request)
  requester = get_employee_by_email(actor['email'])
  if not requester:
    raise HTTPException(status_code=400, detail={'message': 'Requester must exist in employee directory.'})

  project_code = normalize_item(payload.get('projectCode')).upper()
  expense_type = normalize_item(payload.get('expenseType'))
  description = normalize_item(payload.get('description'))
  currency = normalize_item(payload.get('currency')).upper()
  expense_date = normalize_item(payload.get('expenseDate'))

  if not project_code or not expense_type or not description or not currency or not expense_date:
    raise HTTPException(status_code=400, detail={'message': 'Missing required claim fields.'})

  project = get_project_by_code(project_code)
  if not project:
    raise HTTPException(status_code=400, detail={'message': 'Project not found in settings.'})

  settings = get_settings()
  if expense_type not in settings.get('expenseTypes', []):
    raise HTTPException(status_code=400, detail={'message': 'Expense type must be configured in settings.'})

  if currency not in settings.get('currencies', []):
    raise HTTPException(status_code=400, detail={'message': 'Currency must be configured in settings.'})

  try:
    amount = float(payload.get('amount') or 0)
  except Exception:
    raise HTTPException(status_code=400, detail={'message': 'Amount must be a valid number.'})

  if amount <= 0:
    raise HTTPException(status_code=400, detail={'message': 'Amount must be greater than 0.'})

  try:
    datetime.strptime(expense_date, '%Y-%m-%d')
  except Exception:
    raise HTTPException(status_code=400, detail={'message': 'expenseDate must be in YYYY-MM-DD format.'})

  claim_id = f"CLM-{next_counter('claim')}"
  document = {
    'id': claim_id,
    'requesterEmail': actor['email'],
    'requesterName': requester.get('name') or actor['name'],
    'supervisorEmail': project['supervisorEmail'],
    'projectCode': project_code,
    'expenseType': expense_type,
    'amount': round(amount, 2),
    'currency': currency,
    'expenseDate': expense_date,
    'description': description,
    'stage': 'submitted',
    'supervisorDecision': None,
    'settlement': None,
    'createdAt': now_iso(),
    'updatedAt': now_iso(),
  }
  db.claims.insert_one(document)
  return strip_mongo_id(document)


@app.post('/api/claims/{claim_id}/supervisor-decision')
def claim_supervisor_decision(request: Request, claim_id: str, payload: dict = Body(default={})):  # noqa: B008
  actor = get_actor(request)
  claim_doc = db.claims.find_one({'id': claim_id})
  if not claim_doc:
    raise HTTPException(status_code=404, detail={'message': 'Claim not found.'})

  if claim_doc.get('stage') != 'submitted':
    raise HTTPException(status_code=409, detail={'message': 'Supervisor decision is allowed only for submitted claims.'})

  if actor['role'] not in {'supervisor', 'admin', 'super_admin'}:
    raise HTTPException(status_code=403, detail={'message': 'Only supervisor/admin can review claims.'})

  if actor['role'] == 'supervisor' and claim_doc.get('supervisorEmail') != actor['email']:
    raise HTTPException(status_code=403, detail={'message': 'You are not the assigned supervisor for this claim.'})

  approved = bool(payload.get('approved'))
  comment = normalize_item(payload.get('comment'))
  stage = 'supervisor_approved' if approved else 'rejected'

  decision = {
    'approved': approved,
    'comment': comment,
    'actedBy': payload.get('actedBy') or actor['name'],
    'actedAt': now_iso(),
  }

  db.claims.update_one(
    {'id': claim_id},
    {'$set': {'stage': stage, 'supervisorDecision': decision, 'updatedAt': now_iso()}},
  )
  return db.claims.find_one({'id': claim_id}, {'_id': 0})


@app.post('/api/claims/{claim_id}/admin-settle')
def claim_admin_settle(request: Request, claim_id: str, payload: dict = Body(default={})):  # noqa: B008
  actor = get_actor(request)
  if actor['role'] not in {'admin', 'super_admin'}:
    raise HTTPException(status_code=403, detail={'message': 'Only admin can settle claims.'})

  claim_doc = db.claims.find_one({'id': claim_id})
  if not claim_doc:
    raise HTTPException(status_code=404, detail={'message': 'Claim not found.'})

  if claim_doc.get('stage') != 'supervisor_approved':
    raise HTTPException(status_code=409, detail={'message': 'Claim can be settled only after supervisor approval.'})

  settlement = {
    'settledBy': payload.get('settledBy') or actor['name'],
    'settledAt': now_iso(),
    'note': normalize_item(payload.get('note')),
  }

  db.claims.update_one(
    {'id': claim_id},
    {'$set': {'stage': 'reimbursed', 'settlement': settlement, 'updatedAt': now_iso()}},
  )
  return db.claims.find_one({'id': claim_id}, {'_id': 0})


@app.post('/api/travel/requests', status_code=201)
def create_travel_request(payload: dict = Body(default={})):  # noqa: B008
  required = ['requesterEmail', 'requesterName', 'travelMode', 'fromCity', 'toCity', 'projectCode']
  if any(not payload.get(field) for field in required):
    raise HTTPException(status_code=400, detail={'message': 'Missing required trip fields.'})

  if payload.get('tripType') not in {'one_way', 'round_trip'}:
    raise HTTPException(status_code=400, detail={'message': 'tripType must be one_way or round_trip.'})

  if not payload.get('travelDate'):
    raise HTTPException(status_code=400, detail={'message': 'travelDate is required.'})

  if not payload.get('preferredDepartureTime'):
    raise HTTPException(status_code=400, detail={'message': 'preferredDepartureTime is required.'})

  from_city = normalize_item(payload.get('fromCity')).lower()
  to_city = normalize_item(payload.get('toCity')).lower()
  if from_city == to_city:
    raise HTTPException(status_code=400, detail={'message': 'From and To cannot be the same city.'})

  try:
    travel_date_parsed = datetime.strptime(str(payload.get('travelDate')), '%Y-%m-%d').date()
  except Exception:
    raise HTTPException(status_code=400, detail={'message': 'travelDate must be a valid date in YYYY-MM-DD format.'})

  if payload.get('tripType') == 'round_trip':
    if not payload.get('returnDate'):
      raise HTTPException(status_code=400, detail={'message': 'returnDate is required for round_trip.'})

    if not payload.get('preferredReturnTime'):
      raise HTTPException(status_code=400, detail={'message': 'preferredReturnTime is required for round_trip.'})

    try:
      return_date_parsed = datetime.strptime(str(payload.get('returnDate')), '%Y-%m-%d').date()
    except Exception:
      raise HTTPException(status_code=400, detail={'message': 'returnDate must be a valid date in YYYY-MM-DD format.'})

    if return_date_parsed <= travel_date_parsed:
      raise HTTPException(status_code=400, detail={'message': 'returnDate must be after travelDate.'})

  travelers = payload.get('travelers')
  if not isinstance(travelers, list) or len(travelers) == 0:
    raise HTTPException(status_code=400, detail={'message': 'At least one traveler is required.'})

  project = get_project_by_code(payload.get('projectCode'))
  if not project:
    raise HTTPException(status_code=400, detail={'message': 'Project not found in settings.'})

  requester = get_employee_by_email(payload.get('requesterEmail'))
  if not requester:
    raise HTTPException(status_code=400, detail={'message': 'Requester email is not in employee directory.'})

  request_id = f"TRF-{next_counter('travel_request')}"
  document = {
    'id': request_id,
    'requesterEmail': payload.get('requesterEmail'),
    'requesterName': payload.get('requesterName'),
    'supervisorEmail': project['supervisorEmail'],
    'travelMode': payload.get('travelMode'),
    'tripType': payload.get('tripType'),
    'fromCity': payload.get('fromCity'),
    'toCity': payload.get('toCity'),
    'travelDate': payload.get('travelDate'),
    'returnDate': payload.get('returnDate') or None,
    'preferredDepartureTime': payload.get('preferredDepartureTime'),
    'preferredReturnTime': payload.get('preferredReturnTime') or None,
    'flexibleDates': bool(payload.get('flexibleDates')),
    'mealPreference': payload.get('mealPreference'),
    'urgency': payload.get('urgency'),
    'remarks': payload.get('remarks') or '',
    'projectCode': project['code'],
    'ticketCount': int(payload.get('ticketCount') or 1),
    'travelers': travelers,
    'stage': 'submitted',
    'adminOptions': [],
    'selectedOptionId': None,
    'supervisorApproval': None,
    'ticketAttachment': None,
    'createdAt': now_iso(),
    'updatedAt': now_iso(),
  }
  db.travel_requests.insert_one(document)
  return strip_mongo_id(document)


@app.post('/api/travel/requests/{request_id}/admin-options')
def provide_admin_options(request_id: str, payload: dict = Body(default={})):  # noqa: B008
  options = payload.get('options')
  if not isinstance(options, list) or len(options) == 0:
    raise HTTPException(status_code=400, detail={'message': 'Provide one or more options with price.'})

  request_doc = db.travel_requests.find_one({'id': request_id})
  if not request_doc:
    raise HTTPException(status_code=404, detail={'message': 'Request not found.'})

  if request_doc.get('stage') not in {'submitted', 'more_options_requested'}:
    raise HTTPException(status_code=409, detail={'message': 'Options can only be added for submitted requests.'})

  admin_options = []
  for option in options:
    option_id = f"OPT-{next_counter('option')}"
    admin_options.append(
      {
        'id': option_id,
        'label': option.get('label'),
        'details': option.get('details'),
        'price': float(option.get('price') or 0),
        'currency': option.get('currency') or 'USD',
      }
    )

  db.travel_requests.update_one(
    {'id': request_id},
    {
      '$set': {'adminOptions': admin_options, 'stage': 'options_provided', 'updatedAt': now_iso()},
      '$unset': {'moreOptionsRequest': '', 'unavailableSelection': ''},
    },
  )

  updated = db.travel_requests.find_one({'id': request_id}, {'_id': 0})
  return updated


@app.post('/api/travel/requests/{request_id}/employee-choice')
def employee_choice(request_id: str, payload: dict = Body(default={})):  # noqa: B008
  option_id = payload.get('optionId')
  if not option_id:
    raise HTTPException(status_code=400, detail={'message': 'optionId is required.'})

  request_doc = db.travel_requests.find_one({'id': request_id})
  if not request_doc:
    raise HTTPException(status_code=404, detail={'message': 'Request not found.'})

  if request_doc.get('stage') != 'options_provided':
    raise HTTPException(status_code=409, detail={'message': 'Employee can choose only after admin options are provided.'})

  valid = any(option.get('id') == option_id for option in request_doc.get('adminOptions', []))
  if not valid:
    raise HTTPException(status_code=400, detail={'message': 'Selected option does not exist.'})

  db.travel_requests.update_one(
    {'id': request_id},
    {'$set': {'selectedOptionId': option_id, 'stage': 'employee_selected', 'updatedAt': now_iso()}},
  )
  updated = db.travel_requests.find_one({'id': request_id}, {'_id': 0})
  return updated


@app.post('/api/travel/requests/{request_id}/request-more-options')
def request_more_options(request_id: str, payload: dict = Body(default={})):  # noqa: B008
  request_doc = db.travel_requests.find_one({'id': request_id})
  if not request_doc:
    raise HTTPException(status_code=404, detail={'message': 'Request not found.'})

  if request_doc.get('stage') != 'options_provided':
    raise HTTPException(status_code=409, detail={'message': 'Can request more options only after admin options are provided.'})

  request_meta = {
    'requestedBy': payload.get('requestedBy') or request_doc.get('requesterName') or 'Requester',
    'requestedAt': now_iso(),
    'comment': payload.get('comment') or '',
  }

  db.travel_requests.update_one(
    {'id': request_id},
    {'$set': {'stage': 'more_options_requested', 'moreOptionsRequest': request_meta, 'updatedAt': now_iso()}},
  )
  updated = db.travel_requests.find_one({'id': request_id}, {'_id': 0})
  return updated


@app.post('/api/travel/requests/{request_id}/admin-option-unavailable')
def admin_option_unavailable(request_id: str, payload: dict = Body(default={})):  # noqa: B008
  request_doc = db.travel_requests.find_one({'id': request_id})
  if not request_doc:
    raise HTTPException(status_code=404, detail={'message': 'Request not found.'})

  if request_doc.get('stage') != 'employee_selected':
    raise HTTPException(status_code=409, detail={'message': 'Option can be marked unavailable only after employee selects an option.'})

  option_id = payload.get('optionId') or request_doc.get('selectedOptionId')
  if not option_id:
    raise HTTPException(status_code=400, detail={'message': 'No selected option found to mark unavailable.'})

  options = request_doc.get('adminOptions', [])
  valid = any(option.get('id') == option_id for option in options)
  if not valid:
    raise HTTPException(status_code=400, detail={'message': 'Selected option does not exist.'})

  filtered_options = [option for option in options if option.get('id') != option_id]
  unavailable_meta = {
    'optionId': option_id,
    'reason': payload.get('reason') or 'Selected option is no longer available.',
    'markedAt': now_iso(),
  }

  db.travel_requests.update_one(
    {'id': request_id},
    {
      '$set': {
        'adminOptions': filtered_options,
        'selectedOptionId': None,
        'stage': 'options_provided',
        'unavailableSelection': unavailable_meta,
        'updatedAt': now_iso(),
      }
    },
  )
  updated = db.travel_requests.find_one({'id': request_id}, {'_id': 0})
  return updated


@app.post('/api/travel/requests/{request_id}/supervisor-approval')
def supervisor_approval(request_id: str, payload: dict = Body(default={})):  # noqa: B008
  request_doc = db.travel_requests.find_one({'id': request_id})
  if not request_doc:
    raise HTTPException(status_code=404, detail={'message': 'Request not found.'})

  if request_doc.get('stage') != 'employee_selected':
    raise HTTPException(status_code=409, detail={'message': 'Supervisor can approve only after employee selects an option.'})

  approval = {
    'approvedBy': payload.get('approvedBy') or 'Supervisor',
    'approvedAt': now_iso(),
    'comment': payload.get('comment') or '',
  }

  db.travel_requests.update_one(
    {'id': request_id},
    {'$set': {'supervisorApproval': approval, 'stage': 'supervisor_approved', 'updatedAt': now_iso()}},
  )
  updated = db.travel_requests.find_one({'id': request_id}, {'_id': 0})
  return updated


@app.post('/api/travel/requests/{request_id}/admin-book')
async def admin_book(
  request_id: str,
  request: Request,
  ticket_file: UploadFile = File(...),  # noqa: B008
  bookedBy: str | None = Form(default=None),  # noqa: N803
):
  if not ticket_file.filename:
    raise HTTPException(status_code=400, detail={'message': 'ticket_file is required to book ticket.'})

  request_doc = db.travel_requests.find_one({'id': request_id})
  if not request_doc:
    raise HTTPException(status_code=404, detail={'message': 'Request not found.'})

  if request_doc.get('stage') != 'supervisor_approved':
    raise HTTPException(status_code=409, detail={'message': 'Admin can book only after supervisor approval.'})

  safe_name = f"{request_id}-{uuid.uuid4().hex}-{ticket_file.filename}"
  target_path = UPLOADS_DIR / safe_name
  content = await ticket_file.read()
  target_path.write_bytes(content)

  attachment = {
    'fileName': ticket_file.filename,
    'ticketUrl': str(request.base_url).rstrip('/') + f"/uploads/{safe_name}",
    'attachedAt': now_iso(),
    'bookedBy': bookedBy or 'Travel Admin Team',
  }

  db.travel_requests.update_one(
    {'id': request_id},
    {'$set': {'ticketAttachment': attachment, 'stage': 'booked', 'updatedAt': now_iso()}},
  )
  updated = db.travel_requests.find_one({'id': request_id}, {'_id': 0})
  return updated


def validate_library_file(file_name: str, content_type: str | None):
  lower_name = str(file_name or '').lower()
  lower_content_type = str(content_type or '').lower()
  if lower_name.endswith('.pdf') or lower_content_type == 'application/pdf':
    return 'application/pdf', 'pdf'
  if lower_name.endswith('.md') or 'markdown' in lower_content_type or lower_name.endswith('.txt'):
    return 'text/markdown', 'md'
  raise HTTPException(status_code=400, detail={'message': 'Only PDF and Markdown files are supported.'})


@app.get('/api/document-library/categories')
def list_document_categories():
  categories = list(db.document_library_categories.find({'isDeleted': {'$ne': True}}, {'_id': 0}).sort('name', 1))
  return {'items': categories}


@app.post('/api/document-library/categories', status_code=201)
def create_document_category(request: Request, payload: dict = Body(default={})):  # noqa: B008
  actor = get_actor(request)
  require_admin(actor)

  name = normalize_item(payload.get('name'))
  if not name:
    raise HTTPException(status_code=400, detail={'message': 'Category name is required.'})
  description = normalize_item(payload.get('description'))
  tags = parse_tags(payload.get('tags') if isinstance(payload.get('tags'), str) else ','.join(payload.get('tags') or []))
  existing = db.document_library_categories.find_one({'name': {'$regex': f'^{re.escape(name)}$', '$options': 'i'}, 'isDeleted': {'$ne': True}})
  if existing:
    raise HTTPException(status_code=409, detail={'message': 'Category with this name already exists.'})

  category_id = f"DOC-CAT-{next_counter('document_category')}"
  now = now_iso()
  category = {
    'id': category_id,
    'name': name,
    'description': description,
    'tags': tags,
    'createdAt': now,
    'createdByEmail': actor['email'],
    'updatedAt': now,
    'updatedByEmail': actor['email'],
    'isDeleted': False,
  }
  db.document_library_categories.insert_one(category)
  audit_document_event(actor, 'category_created', 'category', category_id, f'Created category {name}', {'tags': tags})
  create_system_notification(
    'documents',
    'document-library',
    category_id,
    f"New document category: {name}",
    f"{actor['name']} created a new library category.",
  )
  return strip_mongo_id(category)


@app.put('/api/document-library/categories/{category_id}')
def update_document_category(request: Request, category_id: str, payload: dict = Body(default={})):  # noqa: B008
  actor = get_actor(request)
  require_admin(actor)

  category = db.document_library_categories.find_one({'id': category_id, 'isDeleted': {'$ne': True}})
  if not category:
    raise HTTPException(status_code=404, detail={'message': 'Category not found.'})

  next_name = normalize_item(payload.get('name') if payload.get('name') is not None else category.get('name'))
  if not next_name:
    raise HTTPException(status_code=400, detail={'message': 'Category name is required.'})
  duplicate = db.document_library_categories.find_one(
    {
      'id': {'$ne': category_id},
      'name': {'$regex': f'^{re.escape(next_name)}$', '$options': 'i'},
      'isDeleted': {'$ne': True},
    }
  )
  if duplicate:
    raise HTTPException(status_code=409, detail={'message': 'Category with this name already exists.'})

  next_description = normalize_item(payload.get('description') if payload.get('description') is not None else category.get('description'))
  raw_tags = payload.get('tags')
  if raw_tags is None:
    next_tags = category.get('tags') or []
  elif isinstance(raw_tags, list):
    next_tags = parse_tags(','.join(raw_tags))
  else:
    next_tags = parse_tags(str(raw_tags))

  updates = {
    'name': next_name,
    'description': next_description,
    'tags': next_tags,
    'updatedAt': now_iso(),
    'updatedByEmail': actor['email'],
  }
  db.document_library_categories.update_one({'id': category_id}, {'$set': updates})
  db.document_library_documents.update_many(
    {'categoryId': category_id, 'isDeleted': {'$ne': True}},
    {'$set': {'categoryName': next_name, 'updatedAt': now_iso(), 'updatedByEmail': actor['email']}},
  )
  audit_document_event(actor, 'category_updated', 'category', category_id, f'Updated category {next_name}', {'tags': next_tags})
  return db.document_library_categories.find_one({'id': category_id}, {'_id': 0})


@app.get('/api/document-library')
def search_document_library(
  request: Request,
  q: str | None = Query(default=None),  # noqa: B008
  categoryId: str | None = Query(default=None),  # noqa: N803,B008
  tag: str | None = Query(default=None),  # noqa: B008
  limit: int = Query(default=40, ge=1, le=200),  # noqa: B008
):
  _actor = get_actor(request)
  query: dict = {'isDeleted': {'$ne': True}}
  normalized_category = normalize_item(categoryId)
  if normalized_category:
    query['categoryId'] = normalized_category

  normalized_tag = normalize_item(tag).lower()
  if normalized_tag:
    query['tags'] = normalized_tag

  search_query = normalize_item(q)
  projection = {'_id': 0, 'indexText': 0}
  docs: list[dict] = []
  if search_query:
    pipeline = [
      {'$match': query},
      {'$match': {'$text': {'$search': search_query}}},
      {'$addFields': {'_score': {'$meta': 'textScore'}}},
      {'$sort': {'_score': -1, 'updatedAt': -1}},
      {'$limit': limit},
      {'$project': projection},
    ]
    docs = list(db.document_library_documents.aggregate(pipeline))
    if not docs:
      regex = re.escape(search_query)
      docs = list(
        db.document_library_documents.find(
          {
            **query,
            '$or': [
              {'title': {'$regex': regex, '$options': 'i'}},
              {'description': {'$regex': regex, '$options': 'i'}},
              {'tags': {'$regex': regex, '$options': 'i'}},
              {'categoryName': {'$regex': regex, '$options': 'i'}},
              {'indexText': {'$regex': regex, '$options': 'i'}},
            ],
          },
          projection,
        )
        .sort('updatedAt', -1)
        .limit(limit)
      )
  else:
    docs = list(db.document_library_documents.find(query, projection).sort('updatedAt', -1).limit(limit))

  categories = list(db.document_library_categories.find({'isDeleted': {'$ne': True}}, {'_id': 0}).sort('name', 1))
  return {
    'items': [serialize_document_summary(doc) for doc in docs],
    'categories': categories,
  }


@app.post('/api/document-library/documents', status_code=201)
async def create_document(
  request: Request,
  categoryId: str = Form(...),  # noqa: N803
  title: str = Form(...),
  description: str | None = Form(default=''),
  tags: str | None = Form(default=''),
  changeNote: str | None = Form(default='Initial version'),  # noqa: N803
  document_file: UploadFile = File(...),  # noqa: B008
):
  actor = get_actor(request)
  require_admin(actor)

  category_id = normalize_item(categoryId)
  category = db.document_library_categories.find_one({'id': category_id, 'isDeleted': {'$ne': True}})
  if not category:
    raise HTTPException(status_code=400, detail={'message': 'Valid category is required.'})

  normalized_title = normalize_item(title)
  if not normalized_title:
    raise HTTPException(status_code=400, detail={'message': 'Document title is required.'})
  if not document_file.filename:
    raise HTTPException(status_code=400, detail={'message': 'Document file is required.'})

  content_type, _ = validate_library_file(document_file.filename, document_file.content_type)
  content = await document_file.read()
  if not content:
    raise HTTPException(status_code=400, detail={'message': 'Uploaded file is empty.'})

  document_id = f"DOC-{next_counter('document')}"
  version_number = 1
  version_id = f"DOCV-{next_counter('document_version')}"
  safe_name = sanitize_filename(document_file.filename)
  storage_key = f"document-library/{document_id}/v{version_number}/{uuid.uuid4().hex}-{safe_name}"
  storage = store_document_bytes(storage_key, content, content_type)
  index_text = extract_index_text(document_file.filename, content_type, content)

  now = now_iso()
  parsed_tags = parse_tags(tags)
  document = {
    'id': document_id,
    'title': normalized_title,
    'description': normalize_item(description),
    'categoryId': category_id,
    'categoryName': category.get('name'),
    'tags': parsed_tags,
    'latestVersion': version_number,
    'latestVersionId': version_id,
    'latestFileName': document_file.filename,
    'latestContentType': content_type,
    'latestSizeBytes': len(content),
    'latestUploadedAt': now,
    'latestUploadedByEmail': actor['email'],
    'indexText': index_text,
    'createdAt': now,
    'createdByEmail': actor['email'],
    'updatedAt': now,
    'updatedByEmail': actor['email'],
    'isDeleted': False,
  }
  version = {
    'id': version_id,
    'documentId': document_id,
    'versionNumber': version_number,
    'fileName': document_file.filename,
    'contentType': content_type,
    'sizeBytes': len(content),
    'storageBucket': storage['bucket'],
    'storageKey': storage['key'],
    'textExtract': index_text[:200000],
    'changeNote': normalize_item(changeNote),
    'uploadedAt': now,
    'uploadedByEmail': actor['email'],
    'uploadedByName': actor['name'],
  }
  db.document_library_documents.insert_one(document)
  db.document_library_versions.insert_one(version)
  audit_document_event(actor, 'document_created', 'document', document_id, f'Created document {normalized_title}', {'categoryId': category_id})
  audit_document_event(actor, 'document_version_added', 'version', version_id, 'Added v1', {'documentId': document_id, 'versionNumber': 1})
  create_system_notification(
    'documents',
    'document-library',
    document_id,
    f"New document: {normalized_title}",
    f"{actor['name']} uploaded a new document in {category.get('name')}.",
  )
  return {'document': serialize_document_summary(document), 'version': strip_mongo_id(version)}


@app.put('/api/document-library/documents/{document_id}')
def update_document_metadata(request: Request, document_id: str, payload: dict = Body(default={})):  # noqa: B008
  actor = get_actor(request)
  require_admin(actor)

  document = db.document_library_documents.find_one({'id': document_id, 'isDeleted': {'$ne': True}})
  if not document:
    raise HTTPException(status_code=404, detail={'message': 'Document not found.'})

  title = normalize_item(payload.get('title') if payload.get('title') is not None else document.get('title'))
  if not title:
    raise HTTPException(status_code=400, detail={'message': 'title is required.'})
  description = normalize_item(payload.get('description') if payload.get('description') is not None else document.get('description'))
  category_id = normalize_item(payload.get('categoryId') if payload.get('categoryId') is not None else document.get('categoryId'))
  category = db.document_library_categories.find_one({'id': category_id, 'isDeleted': {'$ne': True}})
  if not category:
    raise HTTPException(status_code=400, detail={'message': 'Valid category is required.'})

  raw_tags = payload.get('tags')
  if raw_tags is None:
    parsed_tags = document.get('tags') or []
  elif isinstance(raw_tags, list):
    parsed_tags = parse_tags(','.join(raw_tags))
  else:
    parsed_tags = parse_tags(str(raw_tags))

  updates = {
    'title': title,
    'description': description,
    'categoryId': category_id,
    'categoryName': category.get('name'),
    'tags': parsed_tags,
    'updatedAt': now_iso(),
    'updatedByEmail': actor['email'],
  }
  db.document_library_documents.update_one({'id': document_id}, {'$set': updates})
  audit_document_event(actor, 'document_updated', 'document', document_id, f'Updated metadata for {title}', {'categoryId': category_id})
  return {'document': serialize_document_summary(db.document_library_documents.find_one({'id': document_id}, {'_id': 0}))}


@app.post('/api/document-library/documents/{document_id}/versions', status_code=201)
async def upload_document_version(
  request: Request,
  document_id: str,
  changeNote: str | None = Form(default=''),  # noqa: N803
  document_file: UploadFile = File(...),  # noqa: B008
):
  actor = get_actor(request)
  require_admin(actor)

  document = db.document_library_documents.find_one({'id': document_id, 'isDeleted': {'$ne': True}})
  if not document:
    raise HTTPException(status_code=404, detail={'message': 'Document not found.'})
  if not document_file.filename:
    raise HTTPException(status_code=400, detail={'message': 'Document file is required.'})

  content_type, _ = validate_library_file(document_file.filename, document_file.content_type)
  content = await document_file.read()
  if not content:
    raise HTTPException(status_code=400, detail={'message': 'Uploaded file is empty.'})

  version_number = int(document.get('latestVersion') or 1) + 1
  version_id = f"DOCV-{next_counter('document_version')}"
  safe_name = sanitize_filename(document_file.filename)
  storage_key = f"document-library/{document_id}/v{version_number}/{uuid.uuid4().hex}-{safe_name}"
  storage = store_document_bytes(storage_key, content, content_type)
  index_text = extract_index_text(document_file.filename, content_type, content)
  now = now_iso()

  version = {
    'id': version_id,
    'documentId': document_id,
    'versionNumber': version_number,
    'fileName': document_file.filename,
    'contentType': content_type,
    'sizeBytes': len(content),
    'storageBucket': storage['bucket'],
    'storageKey': storage['key'],
    'textExtract': index_text[:200000],
    'changeNote': normalize_item(changeNote),
    'uploadedAt': now,
    'uploadedByEmail': actor['email'],
    'uploadedByName': actor['name'],
  }
  db.document_library_versions.insert_one(version)
  db.document_library_documents.update_one(
    {'id': document_id},
    {
      '$set': {
        'latestVersion': version_number,
        'latestVersionId': version_id,
        'latestFileName': document_file.filename,
        'latestContentType': content_type,
        'latestSizeBytes': len(content),
        'latestUploadedAt': now,
        'latestUploadedByEmail': actor['email'],
        'indexText': index_text,
        'updatedAt': now,
        'updatedByEmail': actor['email'],
      }
    },
  )
  audit_document_event(actor, 'document_version_added', 'version', version_id, f'Uploaded v{version_number}', {'documentId': document_id, 'versionNumber': version_number})
  create_system_notification(
    'documents',
    'document-library',
    document_id,
    f"Document updated: {document.get('title')}",
    f"{actor['name']} uploaded version {version_number}.",
  )
  updated_doc = db.document_library_documents.find_one({'id': document_id}, {'_id': 0})
  return {'document': serialize_document_summary(updated_doc), 'version': strip_mongo_id(version)}


@app.get('/api/document-library/documents/{document_id}')
def get_document(document_id: str):
  document = db.document_library_documents.find_one({'id': document_id, 'isDeleted': {'$ne': True}}, {'_id': 0})
  if not document:
    raise HTTPException(status_code=404, detail={'message': 'Document not found.'})
  versions_count = db.document_library_versions.count_documents({'documentId': document_id})
  return {'document': serialize_document_summary(document), 'versionsCount': versions_count}


@app.get('/api/document-library/documents/{document_id}/versions')
def list_document_versions(document_id: str):
  document = db.document_library_documents.find_one({'id': document_id, 'isDeleted': {'$ne': True}}, {'_id': 0})
  if not document:
    raise HTTPException(status_code=404, detail={'message': 'Document not found.'})
  versions = list(db.document_library_versions.find({'documentId': document_id}, {'_id': 0, 'textExtract': 0}).sort('versionNumber', -1))
  return {'items': versions}


@app.get('/api/document-library/documents/{document_id}/audit')
def document_audit(document_id: str, limit: int = Query(default=120, ge=1, le=500)):  # noqa: B008
  query = {'$or': [{'targetId': document_id}, {'metadata.documentId': document_id}]}
  items = list(db.document_library_audit.find(query, {'_id': 0}).sort('createdAt', -1).limit(limit))
  return {'items': items}


@app.get('/api/document-library/activity')
def document_activity(request: Request, limit: int = Query(default=120, ge=1, le=500)):  # noqa: B008
  _actor = get_actor(request)
  items = list(db.document_library_audit.find({}, {'_id': 0}).sort('createdAt', -1).limit(limit))
  return {'items': items}


@app.get('/api/document-library/documents/{document_id}/versions/{version_number}/markdown')
def get_document_markdown(document_id: str, version_number: int):
  version = db.document_library_versions.find_one({'documentId': document_id, 'versionNumber': version_number}, {'_id': 0})
  if not version:
    raise HTTPException(status_code=404, detail={'message': 'Version not found.'})
  content_type = str(version.get('contentType') or '').lower()
  if 'markdown' not in content_type and not str(version.get('fileName') or '').lower().endswith(('.md', '.txt')):
    raise HTTPException(status_code=400, detail={'message': 'Selected version is not a Markdown document.'})
  payload = load_document_bytes(str(version.get('storageBucket') or ''), str(version.get('storageKey') or ''))
  text = payload.decode('utf-8', errors='ignore')
  return {'content': text}


@app.get('/api/document-library/documents/{document_id}/versions/{version_number}/file')
def stream_document_file(document_id: str, version_number: int):
  version = db.document_library_versions.find_one({'documentId': document_id, 'versionNumber': version_number}, {'_id': 0})
  if not version:
    raise HTTPException(status_code=404, detail={'message': 'Version not found.'})
  file_bytes = load_document_bytes(str(version.get('storageBucket') or ''), str(version.get('storageKey') or ''))
  content_type = str(version.get('contentType') or 'application/octet-stream')
  file_name = sanitize_filename(str(version.get('fileName') or f"{document_id}-v{version_number}"))
  headers = {'Content-Disposition': f'inline; filename="{file_name}"'}
  return StreamingResponse(io.BytesIO(file_bytes), media_type=content_type, headers=headers)


@app.exception_handler(HTTPException)
async def http_exception_handler(_request, exc: HTTPException):
  if isinstance(exc.detail, dict) and 'message' in exc.detail:
    return JSONResponse(status_code=exc.status_code, content=exc.detail)

  return JSONResponse(status_code=exc.status_code, content={'message': str(exc.detail)})
