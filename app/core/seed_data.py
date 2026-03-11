from datetime import datetime, timezone


def now_iso() -> str:
  return datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z')


def dashboard_data() -> dict:
  return {
    'sidebarSections': [
      {
        'id': 'main',
        'label': 'MAIN',
        'items': [
          {'id': 'dashboard', 'label': 'Dashboard', 'icon': 'grid', 'active': True},
          {'id': 'news', 'label': 'Company News', 'icon': 'news'},
          {'id': 'orbit-chirp', 'label': 'OrbitChirp', 'icon': 'news'},
        ],
      },
      {
        'id': 'services',
        'label': 'SERVICES',
        'items': [
          {'id': 'travel', 'label': 'Travel Management', 'icon': 'plane'},
          {'id': 'claims', 'label': 'Claims & Expenses', 'icon': 'receipt'},
          {'id': 'leave', 'label': 'Leave Requests', 'icon': 'calendar'},
        ],
      },
      {
        'id': 'management',
        'label': 'MANAGEMENT',
        'items': [
          {'id': 'document-library', 'label': 'Document Library', 'icon': 'folder'},
          {'id': 'reports', 'label': 'Reports', 'icon': 'report'},
        ],
      },
      {
        'id': 'support',
        'label': 'SUPPORT',
        'items': [
          {'id': 'help', 'label': 'Help Center', 'icon': 'help'},
          {'id': 'preferences', 'label': 'Preferences', 'icon': 'bell'},
          {'id': 'settings', 'label': 'Settings', 'icon': 'report'},
        ],
      },
    ],
    'profileData': {'name': 'Sarah Connor', 'role': 'Product Manager'},
    'summaryCards': [
      {
        'id': 'claims',
        'icon': 'documentDollar',
        'title': 'Pending Claims',
        'value': '3',
        'meta': 'waiting approval',
        'cta': 'Review Claims',
        'badgeText': 'Action Required',
        'badgeVariant': 'action',
      },
      {
        'id': 'trip',
        'icon': 'airplane',
        'title': 'Next Business Trip',
        'value': 'London, UK',
        'meta': 'Nov 12 - Nov 15, 2023',
        'cta': 'View Itinerary',
        'badgeText': 'Upcoming',
        'badgeVariant': 'upcoming',
      },
    ],
    'announcementCard': {
      'title': 'Annual Company Retreat 2024',
      'subtitle': 'We are excited to announce that the next retreat will be held in Barcelona! Check details.',
      'tag': 'ANNOUNCEMENT',
      'badge': 'New',
      'cta': 'Read Announcement',
    },
    'tripRows': [
      {'id': '#TR-2023-089', 'destination': 'London HQ', 'subtitle': 'Quarterly Review', 'dates': 'Nov 12 - Nov 15', 'status': 'approved', 'icon': 'building'},
      {'id': '#TR-2023-092', 'destination': 'Berlin, DE', 'subtitle': 'Client Meeting', 'dates': 'Dec 05 - Dec 07', 'status': 'pending', 'icon': 'handshake'},
      {'id': '#TR-2023-075', 'destination': 'New York, USA', 'subtitle': 'Tech Conference', 'dates': 'Oct 10 - Oct 14', 'status': 'completed', 'icon': 'event'},
    ],
    'latestNewsItem': {
      'id': 'news-1',
      'category': 'Culture',
      'title': 'Q3 Town Hall Highlights',
      'imageAlt': 'Meeting participants in a boardroom discussion',
    },
    'claimSummary': {'reimbursedYtd': '€4,250', 'pendingApproval': '€320', 'nextPayoutDate': 'Oct 30, 2023'},
    'claimEntries': [
      {'id': 'claim-1', 'icon': 'transport', 'title': 'Uber to terminal 1 Airport ', 'meta': 'Oct 10, 2023 • Travel', 'amount': '€45.50', 'status': 'approved'},
      {'id': 'claim-2', 'icon': 'meal', 'title': 'Client Dinner', 'meta': 'Oct 12, 2023 • Meals', 'amount': '€128.00', 'status': 'pending'},
      {'id': 'claim-3', 'icon': 'hotel', 'title': 'Hotel Stay - NYC', 'meta': 'Oct 14, 2023 • Accommodation', 'amount': '€850.00', 'status': 'approved'},
    ],
    'greetingData': {'heading': 'Good Morning, Sarah!', 'subheading': "Here's what's happening at the company today.", 'dateLabel': 'Oct 24, 2023'},
  }


def settings_doc(accepted_domains: list[str] | None = None) -> dict:
  domains = accepted_domains if accepted_domains else ['evolvus.com']
  return {
    'dateFormat': 'DD MMM, YYYY',
    'acceptedDomains': domains,
    'currencies': ['USD', 'EUR', 'AED'],
    'baseCurrency': 'USD',
    'expenseTypes': ['Travel', 'Meals', 'Hotel', 'Office'],
    'travelModes': ['flight', 'train', 'bus'],
    'mealPreferences': ['veg', 'non-veg', 'vegan', 'none'],
    'urgencies': ['low', 'normal', 'high', 'critical'],
    'leavePolicies': [
      {'type': 'Annual Leave', 'annualQuota': 18},
      {'type': 'Sick Leave', 'annualQuota': 8},
      {'type': 'Casual Leave', 'annualQuota': 6},
    ],
    'newsCategories': ['Culture', 'Operations', 'People', 'Technology', 'Compliance'],
  }


def employees_seed() -> list[dict]:
  return [
    {'email': 'prashant@evolvussolutions.com', 'name': 'Prashant', 'role': 'super_admin'},
    {'email': 'admin@evolvus.com', 'name': 'Orbit Admin', 'role': 'admin'},
    {'email': 's.connor@evolvus.com', 'name': 'Sarah Connor', 'role': 'supervisor'},
    {'email': 'j.reese@evolvus.com', 'name': 'John Reese', 'role': 'employee'},
    {'email': 'm.lee@evolvus.com', 'name': 'Marcus Lee', 'role': 'employee'},
    {'email': 'n.park@evolvus.com', 'name': 'Nina Park', 'role': 'employee'},
    {'email': 'd.kim@evolvus.com', 'name': 'David Kim', 'role': 'supervisor'},
  ]


def projects_seed() -> list[dict]:
  return [
    {'code': 'EV-ORBIT-Q2', 'name': 'Orbit Quarterly Rollout', 'supervisorEmail': 's.connor@evolvus.com'},
    {'code': 'EV-PLATFORM', 'name': 'Platform Modernization', 'supervisorEmail': 's.connor@evolvus.com'},
    {'code': 'EV-SUPPORT', 'name': 'Support Expansion', 'supervisorEmail': 'd.kim@evolvus.com'},
  ]


def travel_requests_seed() -> list[dict]:
  now = now_iso()
  return [
    {
      'id': 'TRF-1001',
      'requesterEmail': 's.connor@evolvus.com',
      'requesterName': 'Sarah Connor',
      'supervisorEmail': 's.connor@evolvus.com',
      'travelMode': 'flight',
      'tripType': 'round_trip',
      'fromCity': 'Dubai, UAE',
      'toCity': 'London, UK',
      'travelDate': '2026-04-12',
      'returnDate': '2026-04-16',
      'preferredDepartureTime': '09:00',
      'preferredReturnTime': '15:30',
      'flexibleDates': True,
      'mealPreference': 'veg',
      'urgency': 'high',
      'remarks': 'Window seat preferred',
      'projectCode': 'EV-ORBIT-Q2',
      'ticketCount': 2,
      'travelers': [
        {'name': 'Sarah Connor', 'employeeId': 'EMP-104', 'email': 's.connor@evolvus.com'},
        {'name': 'John Reese', 'employeeId': 'EMP-188', 'email': 'j.reese@evolvus.com'},
      ],
      'stage': 'submitted',
      'adminOptions': [],
      'selectedOptionId': None,
      'supervisorApproval': None,
      'ticketAttachment': None,
      'createdAt': now,
      'updatedAt': now,
    },
    {
      'id': 'TRF-1002',
      'requesterEmail': 'm.lee@evolvus.com',
      'requesterName': 'Marcus Lee',
      'supervisorEmail': 's.connor@evolvus.com',
      'travelMode': 'train',
      'tripType': 'one_way',
      'fromCity': 'Berlin, DE',
      'toCity': 'Munich, DE',
      'travelDate': '2026-04-06',
      'returnDate': None,
      'preferredDepartureTime': '08:00',
      'preferredReturnTime': None,
      'flexibleDates': False,
      'mealPreference': 'non-veg',
      'urgency': 'normal',
      'remarks': '',
      'projectCode': 'EV-PLATFORM',
      'ticketCount': 1,
      'travelers': [{'name': 'Marcus Lee', 'employeeId': 'EMP-230', 'email': 'm.lee@evolvus.com'}],
      'stage': 'options_provided',
      'adminOptions': [
        {'id': 'OPT-301', 'label': 'ICE Flex Fare', 'details': 'Refundable, 2nd class', 'price': 210, 'currency': 'EUR'},
        {'id': 'OPT-302', 'label': 'ICE Saver', 'details': 'Non-refundable, 2nd class', 'price': 140, 'currency': 'EUR'},
      ],
      'selectedOptionId': None,
      'supervisorApproval': None,
      'ticketAttachment': None,
      'createdAt': now,
      'updatedAt': now,
    },
    {
      'id': 'TRF-1003',
      'requesterEmail': 'n.park@evolvus.com',
      'requesterName': 'Nina Park',
      'supervisorEmail': 'd.kim@evolvus.com',
      'travelMode': 'bus',
      'tripType': 'round_trip',
      'fromCity': 'Abu Dhabi, UAE',
      'toCity': 'Muscat, OM',
      'travelDate': '2026-03-20',
      'returnDate': '2026-03-22',
      'preferredDepartureTime': '10:00',
      'preferredReturnTime': '18:00',
      'flexibleDates': False,
      'mealPreference': 'none',
      'urgency': 'normal',
      'remarks': '',
      'projectCode': 'EV-SUPPORT',
      'ticketCount': 1,
      'travelers': [{'name': 'Nina Park', 'employeeId': 'EMP-201', 'email': 'n.park@evolvus.com'}],
      'stage': 'booked',
      'adminOptions': [{'id': 'OPT-300', 'label': 'Premium Coach', 'details': 'Window seat', 'price': 95, 'currency': 'USD'}],
      'selectedOptionId': 'OPT-300',
      'supervisorApproval': {'approvedBy': 'David Kim', 'approvedAt': now, 'comment': 'Approved for client visit'},
      'ticketAttachment': {
        'fileName': 'TRF-1003-ticket.pdf',
        'ticketUrl': 'https://example.com/tickets/TRF-1003.pdf',
        'attachedAt': now,
        'bookedBy': 'Travel Admin Team',
      },
      'createdAt': now,
      'updatedAt': now,
    },
  ]


def claims_seed() -> list[dict]:
  now = now_iso()
  return [
    {
      'id': 'CLM-2001',
      'requesterEmail': 'm.lee@evolvus.com',
      'requesterName': 'Marcus Lee',
      'supervisorEmail': 's.connor@evolvus.com',
      'projectCode': 'EV-PLATFORM',
      'expenseType': 'Travel',
      'amount': 132.50,
      'currency': 'USD',
      'expenseDate': '2026-03-01',
      'description': 'Airport transfer and metro',
      'stage': 'submitted',
      'supervisorDecision': None,
      'settlement': None,
      'createdAt': now,
      'updatedAt': now,
    },
    {
      'id': 'CLM-2002',
      'requesterEmail': 's.connor@evolvus.com',
      'requesterName': 'Sarah Connor',
      'supervisorEmail': 's.connor@evolvus.com',
      'projectCode': 'EV-ORBIT-Q2',
      'expenseType': 'Meals',
      'amount': 84.00,
      'currency': 'EUR',
      'expenseDate': '2026-02-18',
      'description': 'Client dinner during project workshop',
      'stage': 'supervisor_approved',
      'supervisorDecision': {
        'approved': True,
        'comment': 'Within policy',
        'actedBy': 'Sarah Connor',
        'actedAt': now,
      },
      'settlement': None,
      'createdAt': now,
      'updatedAt': now,
    },
    {
      'id': 'CLM-2003',
      'requesterEmail': 'n.park@evolvus.com',
      'requesterName': 'Nina Park',
      'supervisorEmail': 'd.kim@evolvus.com',
      'projectCode': 'EV-SUPPORT',
      'expenseType': 'Hotel',
      'amount': 420.00,
      'currency': 'USD',
      'expenseDate': '2026-01-29',
      'description': 'Hotel stay for support launch',
      'stage': 'reimbursed',
      'supervisorDecision': {
        'approved': True,
        'comment': 'Approved',
        'actedBy': 'David Kim',
        'actedAt': now,
      },
      'settlement': {
        'settledBy': 'Orbit Admin',
        'settledAt': now,
        'note': 'Paid in March payroll',
      },
      'createdAt': now,
      'updatedAt': now,
    },
  ]


def leave_requests_seed() -> list[dict]:
  now = now_iso()
  return [
    {
      'id': 'LVR-3001',
      'requesterEmail': 'j.reese@evolvus.com',
      'requesterName': 'John Reese',
      'supervisorEmail': 's.connor@evolvus.com',
      'projectCode': 'EV-PLATFORM',
      'requestKind': 'leave',
      'leaveType': 'Annual Leave',
      'fromDate': '2026-03-18',
      'toDate': '2026-03-20',
      'totalDays': 3,
      'reason': 'Family event',
      'stage': 'submitted',
      'supervisorDecision': None,
      'createdAt': now,
      'updatedAt': now,
    },
    {
      'id': 'LVR-3002',
      'requesterEmail': 'm.lee@evolvus.com',
      'requesterName': 'Marcus Lee',
      'supervisorEmail': 's.connor@evolvus.com',
      'projectCode': 'EV-PLATFORM',
      'requestKind': 'work_from_home',
      'leaveType': 'Work From Home',
      'fromDate': '2026-03-10',
      'toDate': '2026-03-10',
      'totalDays': 1,
      'reason': 'Home internet installation visit',
      'stage': 'approved',
      'supervisorDecision': {
        'approved': True,
        'comment': 'Approved',
        'actedBy': 'Sarah Connor',
        'actedAt': now,
      },
      'createdAt': now,
      'updatedAt': now,
    },
  ]


def company_news_seed() -> list[dict]:
  now = now_iso()
  return [
    {
      'id': 'NEWS-5001',
      'category': 'Culture',
      'title': 'Q3 Town Hall Highlights',
      'content': 'Key takeaways from our quarterly town hall and roadmap updates.',
      'postedBy': 'Orbit Admin',
      'postedAt': now,
      'isArchived': False,
      'archivedAt': None,
      'archivedBy': None,
      'isDeleted': False,
      'deletedAt': None,
      'deletedBy': None,
      'mediaUrl': None,
      'mediaType': None,
      'mediaName': None,
      'createdAt': now,
      'updatedAt': now,
    }
  ]
