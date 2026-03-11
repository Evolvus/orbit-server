from pymongo import MongoClient, ASCENDING, ReturnDocument
from .config import MONGO_URI, MONGO_DB, DEFAULT_ACCEPTED_DOMAINS
from .seed_data import dashboard_data, employees_seed, projects_seed, settings_doc, travel_requests_seed, claims_seed, leave_requests_seed, company_news_seed

client = MongoClient(MONGO_URI)
db = client[MONGO_DB]


def seed_if_needed() -> None:
  db.settings.create_index([('_singleton', ASCENDING)], unique=True)
  db.dashboard.create_index([('_singleton', ASCENDING)], unique=True)
  db.employees.create_index([('email', ASCENDING)], unique=True)
  db.projects.create_index([('code', ASCENDING)], unique=True)
  db.travel_requests.create_index([('id', ASCENDING)], unique=True)
  db.claims.create_index([('id', ASCENDING)], unique=True)
  db.leave_requests.create_index([('id', ASCENDING)], unique=True)
  db.company_news.create_index([('id', ASCENDING)], unique=True)
  db.social_feeds.create_index([('id', ASCENDING)], unique=True)
  db.social_subscriptions.create_index([('email', ASCENDING), ('feedId', ASCENDING)], unique=True)
  db.social_posts.create_index([('id', ASCENDING)], unique=True)
  db.social_post_likes.create_index([('postId', ASCENDING), ('email', ASCENDING)], unique=True)
  db.events.create_index([('id', ASCENDING)], unique=True)
  db.events.create_index([('createdAt', ASCENDING)])
  db.document_library_categories.create_index([('id', ASCENDING)], unique=True)
  db.document_library_categories.create_index([('name', ASCENDING)], unique=True)
  db.document_library_documents.create_index([('id', ASCENDING)], unique=True)
  db.document_library_documents.create_index([('categoryId', ASCENDING), ('updatedAt', ASCENDING)])
  db.document_library_documents.create_index([
    ('title', 'text'),
    ('description', 'text'),
    ('tags', 'text'),
    ('categoryName', 'text'),
    ('indexText', 'text'),
  ])
  db.document_library_versions.create_index([('id', ASCENDING)], unique=True)
  db.document_library_versions.create_index([('documentId', ASCENDING), ('versionNumber', ASCENDING)], unique=True)
  db.document_library_audit.create_index([('targetId', ASCENDING), ('createdAt', ASCENDING)])
  db.system_notifications.create_index([('createdAt', ASCENDING)])
  db.system_notifications.create_index([('recipientEmail', ASCENDING), ('createdAt', ASCENDING)])
  db.notification_delivery_logs.create_index([('deliveryKey', ASCENDING)], unique=True)
  db.notification_delivery_audit.create_index([('createdAt', ASCENDING)])

  if db.settings.count_documents({}) == 0:
    settings = settings_doc(DEFAULT_ACCEPTED_DOMAINS)
    settings['_singleton'] = 'settings'
    db.settings.insert_one(settings)
  else:
    db.settings.update_one({'_singleton': 'settings'}, {'$addToSet': {'acceptedDomains': {'$each': DEFAULT_ACCEPTED_DOMAINS}}})
    existing_settings = db.settings.find_one({'_singleton': 'settings'}) or {}
    settings_defaults = settings_doc(DEFAULT_ACCEPTED_DOMAINS)
    updates = {}
    for key in ['leavePolicies', 'newsCategories']:
      if key not in existing_settings:
        updates[key] = settings_defaults[key]
    if 'leavePolicies' not in existing_settings:
      legacy_leave_types = existing_settings.get('leaveTypes') or []
      legacy_quota = int(existing_settings.get('annualLeaveQuota') or 0)
      if legacy_leave_types:
        per_type = max(1, legacy_quota // max(1, len(legacy_leave_types))) if legacy_quota else 10
        updates['leavePolicies'] = [{'type': str(item), 'annualQuota': per_type} for item in legacy_leave_types]
    if updates:
      db.settings.update_one({'_singleton': 'settings'}, {'$set': updates})

  if db.dashboard.count_documents({}) == 0:
    dashboard = dashboard_data()
    dashboard['_singleton'] = 'dashboard'
    db.dashboard.insert_one(dashboard)

  if db.employees.count_documents({}) == 0:
    db.employees.insert_many(employees_seed())

  if db.projects.count_documents({}) == 0:
    db.projects.insert_many(projects_seed())

  if db.travel_requests.count_documents({}) == 0:
    db.travel_requests.insert_many(travel_requests_seed())

  if db.claims.count_documents({}) == 0:
    db.claims.insert_many(claims_seed())

  if db.leave_requests.count_documents({}) == 0:
    db.leave_requests.insert_many(leave_requests_seed())

  if db.company_news.count_documents({}) == 0:
    db.company_news.insert_many(company_news_seed())
  else:
    db.company_news.update_many(
      {'isArchived': {'$exists': False}},
      {'$set': {'isArchived': False, 'archivedAt': None, 'archivedBy': None}},
    )
    db.company_news.update_many(
      {'isDeleted': {'$exists': False}},
      {'$set': {'isDeleted': False, 'deletedAt': None, 'deletedBy': None}},
    )

  if db.social_feeds.count_documents({}) == 0:
    now = '2026-03-09T00:00:00Z'
    db.social_feeds.insert_one(
      {
        'id': 'FEED-GENERAL',
        'name': 'General',
        'description': 'Non-deletable company-wide feed for everyone.',
        'isGeneral': True,
        'createdByEmail': 'system@orbit',
        'createdByName': 'Orbit System',
        'createdAt': now,
        'updatedAt': now,
      }
    )

  if db.counters.count_documents({'_id': 'travel_request'}) == 0:
    db.counters.insert_one({'_id': 'travel_request', 'value': 1003})

  if db.counters.count_documents({'_id': 'option'}) == 0:
    db.counters.insert_one({'_id': 'option', 'value': 302})

  if db.counters.count_documents({'_id': 'claim'}) == 0:
    db.counters.insert_one({'_id': 'claim', 'value': 2003})

  if db.counters.count_documents({'_id': 'leave_request'}) == 0:
    db.counters.insert_one({'_id': 'leave_request', 'value': 3002})

  if db.counters.count_documents({'_id': 'news'}) == 0:
    db.counters.insert_one({'_id': 'news', 'value': 5001})

  if db.counters.count_documents({'_id': 'social_feed'}) == 0:
    db.counters.insert_one({'_id': 'social_feed', 'value': 1100})

  if db.counters.count_documents({'_id': 'social_post'}) == 0:
    db.counters.insert_one({'_id': 'social_post', 'value': 7000})

  if db.counters.count_documents({'_id': 'event'}) == 0:
    db.counters.insert_one({'_id': 'event', 'value': 800})

  if db.counters.count_documents({'_id': 'document_category'}) == 0:
    db.counters.insert_one({'_id': 'document_category', 'value': 900})

  if db.counters.count_documents({'_id': 'document'}) == 0:
    db.counters.insert_one({'_id': 'document', 'value': 1000})

  if db.counters.count_documents({'_id': 'document_version'}) == 0:
    db.counters.insert_one({'_id': 'document_version', 'value': 2000})


def next_counter(counter_id: str) -> int:
  result = db.counters.find_one_and_update(
    {'_id': counter_id},
    {'$inc': {'value': 1}},
    return_document=ReturnDocument.AFTER,
    upsert=True,
  )
  return int(result['value'])
