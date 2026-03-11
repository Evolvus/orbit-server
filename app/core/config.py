import os
from dotenv import load_dotenv

load_dotenv()

MONGO_URI = os.getenv('MONGO_URI', 'mongodb://127.0.0.1:27017')
MONGO_DB = os.getenv('MONGO_DB', 'evolvus_orbit')
HOST = os.getenv('HOST', '127.0.0.1')
PORT = int(os.getenv('PORT', '4000'))
JWT_SECRET = os.getenv('JWT_SECRET', 'dev-secret-change-this')
JWT_ALGORITHM = os.getenv('JWT_ALGORITHM', 'HS256')
JWT_EXPIRES_HOURS = int(os.getenv('JWT_EXPIRES_HOURS', '12'))
ALLOW_ANY_DOMAIN = os.getenv('ALLOW_ANY_DOMAIN', 'true').lower() == 'true'
SMTP_HOST = os.getenv('SMTP_HOST', '')
SMTP_PORT = int(os.getenv('SMTP_PORT', '587'))
SMTP_USERNAME = os.getenv('SMTP_USERNAME', '')
SMTP_PASSWORD = os.getenv('SMTP_PASSWORD', '')
SMTP_FROM_EMAIL = os.getenv('SMTP_FROM_EMAIL', SMTP_USERNAME or 'no-reply@orbit.local')
SMTP_USE_TLS = os.getenv('SMTP_USE_TLS', 'true').lower() == 'true'
TEAMS_WEBHOOK_URL = os.getenv('TEAMS_WEBHOOK_URL', '')
ORBIT_PORTAL_BASE_URL = os.getenv('ORBIT_PORTAL_BASE_URL', 'http://localhost:5173')
S3_ENDPOINT_URL = os.getenv('S3_ENDPOINT_URL', 'http://127.0.0.1:9100')
S3_REGION = os.getenv('S3_REGION', 'us-east-1')
S3_ACCESS_KEY_ID = os.getenv('S3_ACCESS_KEY_ID', 'minioadmin')
S3_SECRET_ACCESS_KEY = os.getenv('S3_SECRET_ACCESS_KEY', 'minioadmin')
S3_BUCKET = os.getenv('S3_BUCKET', 'orbit-documents')
S3_FORCE_PATH_STYLE = os.getenv('S3_FORCE_PATH_STYLE', 'true').lower() == 'true'

default_domains = os.getenv('DEFAULT_ACCEPTED_DOMAINS', 'evolvus.com,evolvussolutions.com,onmicrosoft.com,outlook.com,hotmail.com,live.com')
DEFAULT_ACCEPTED_DOMAINS = [item.strip().lower() for item in default_domains.split(',') if item.strip()]
