#!/usr/bin/env python3
"""Cleanup utility for Evolvus Orbit MongoDB data.

Examples:
  python scripts/cleanup_orbit_db.py --drop-db --yes
  python scripts/cleanup_orbit_db.py --collections travel_requests,employees --yes
"""

from __future__ import annotations

import argparse
import os
import sys

from dotenv import load_dotenv
from pymongo import MongoClient

DEFAULT_COLLECTIONS = [
  'settings',
  'dashboard',
  'employees',
  'projects',
  'travel_requests',
  'counters',
]


def parse_args() -> argparse.Namespace:
  parser = argparse.ArgumentParser(description='Cleanup Orbit MongoDB data.')
  parser.add_argument(
    '--drop-db',
    action='store_true',
    help='Drop the full Orbit database.',
  )
  parser.add_argument(
    '--collections',
    type=str,
    default=','.join(DEFAULT_COLLECTIONS),
    help='Comma-separated collection names to clear when --drop-db is not used.',
  )
  parser.add_argument('--mongo-uri', type=str, default=None, help='Mongo URI override.')
  parser.add_argument('--db-name', type=str, default=None, help='Database name override.')
  parser.add_argument('--yes', action='store_true', help='Skip confirmation prompt.')
  return parser.parse_args()


def main() -> int:
  load_dotenv()
  args = parse_args()

  mongo_uri = args.mongo_uri or os.getenv('MONGO_URI', 'mongodb://127.0.0.1:27017')
  db_name = args.db_name or os.getenv('MONGO_DB', 'evolvus_orbit')

  collections = [item.strip() for item in (args.collections or '').split(',') if item.strip()]
  if not args.drop_db and not collections:
    print('No collections specified. Use --collections or --drop-db.', file=sys.stderr)
    return 1

  operation = f"drop database '{db_name}'" if args.drop_db else f"clear collections {collections} in '{db_name}'"

  if not args.yes:
    confirmation = input(f"About to {operation} on {mongo_uri}. Type 'yes' to continue: ").strip().lower()
    if confirmation != 'yes':
      print('Aborted.')
      return 1

  client = MongoClient(mongo_uri)
  database = client[db_name]

  if args.drop_db:
    client.drop_database(db_name)
    print(f"Dropped database '{db_name}'.")
    return 0

  for collection in collections:
    result = database[collection].delete_many({})
    print(f"Cleared {collection}: removed {result.deleted_count} documents")

  print('Cleanup completed.')
  return 0


if __name__ == '__main__':
  raise SystemExit(main())
