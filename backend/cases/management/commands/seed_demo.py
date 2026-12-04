from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.db import transaction

from cases import services
from cases.models import Case

USERS = [
    # username, first name, last name, is reviewer
    ("olivia.ops", "Olivia", "Park", False),
    ("omar.ops", "Omar", "Haddad", False),
    ("rita.reviewer", "Rita", "Alvarez", True),
    ("raj.reviewer", "Raj", "Mehta", True),
]

OLIVIA, OMAR, RITA, RAJ = (u[0] for u in USERS)

# A superuser for the Django admin, where the workflow is configured. The
# password is public (it is in the README) because this build only ever runs
# on localhost; a deployment must not seed this account.
ADMIN_USERNAME = "admin"
ADMIN_PASSWORD = "local-admin-only"
PRIOR_AUTH = Case.CaseType.PRIOR_AUTHORIZATION
CLAIM = Case.CaseType.CLAIM_REVIEW
APPEAL = Case.CaseType.APPEAL
ROUTINE, URGENT = Case.Priority.ROUTINE, Case.Priority.URGENT

# Each case is created by `creator`, then walked through `steps` using the
# real workflow service, so seeded data obeys the same rules as live data and
# every case has a genuine history. Everything here is invented.
#
# Together the cases cover every status, and every action at least once.
# The first case stays open: the README's curl example relies on it.
CASES = [
    # --- open ---
    {
        "creator": OLIVIA,
        "title": "MRI lumbar spine: authorization request",
        "description": "Provider requests outpatient imaging after six weeks of conservative treatment.",
        "case_type": PRIOR_AUTH,
        "priority": ROUTINE,
        "member_reference": "MBR-100234",
        "steps": [],
    },
    {
        "creator": OMAR,
        "title": "Home oxygen equipment: authorization request",
        "description": "Durable medical equipment request following hospital discharge.",
        "case_type": PRIOR_AUTH,
        "priority": URGENT,
        "member_reference": "MBR-100562",
        "steps": [],
    },
    {
        # Open again after a reviewer sent it back.
        "creator": OLIVIA,
        "title": "Outpatient knee arthroscopy: authorization request",
        "description": "Surgical authorization request from orthopedic practice.",
        "case_type": PRIOR_AUTH,
        "priority": ROUTINE,
        "member_reference": "MBR-100718",
        "steps": [
            ("submit", OLIVIA, ""),
            ("request_changes", RAJ, "Imaging report is missing. Attach it and resubmit."),
        ],
    },
    # --- in review ---
    {
        "creator": OMAR,
        "title": "Duplicate claim line on inpatient stay",
        "description": "Two identical room-and-board lines billed for the same day.",
        "case_type": CLAIM,
        "priority": URGENT,
        "member_reference": "MBR-100871",
        "steps": [("submit", OMAR, "")],
    },
    {
        # Sent back once, corrected, and waiting for review again.
        "creator": OLIVIA,
        "title": "Appeal of denied out-of-network specialist visit",
        "description": "Member appeals denial, stating no in-network specialist was available.",
        "case_type": APPEAL,
        "priority": ROUTINE,
        "member_reference": "MBR-100309",
        "steps": [
            ("submit", OLIVIA, ""),
            ("request_changes", RITA, "Need the network adequacy search results."),
            ("submit", OLIVIA, "Search results added to the description."),
        ],
    },
    # --- approved, waiting to be completed ---
    {
        "creator": OLIVIA,
        "title": "Appeal of denied physical therapy visits",
        "description": "Member appeals a visit-limit denial.",
        "case_type": APPEAL,
        "priority": ROUTINE,
        "member_reference": "MBR-100415",
        "steps": [
            ("submit", OLIVIA, ""),
            ("approve", RITA, "Documentation supports medical necessity."),
        ],
    },
    {
        "creator": OMAR,
        "title": "Continuous glucose monitor: authorization request",
        "description": "Request for monitor and twelve months of sensors.",
        "case_type": PRIOR_AUTH,
        "priority": URGENT,
        "member_reference": "MBR-100127",
        "steps": [("submit", OMAR, ""), ("approve", RAJ, "")],
    },
    # --- rejected ---
    {
        "creator": OMAR,
        "title": "Cosmetic procedure: authorization request",
        "description": "Request for a procedure with no documented functional impairment.",
        "case_type": PRIOR_AUTH,
        "priority": ROUTINE,
        "member_reference": "MBR-100640",
        "steps": [
            ("submit", OMAR, ""),
            ("reject", RITA, "Excluded benefit: cosmetic, no functional indication."),
        ],
    },
    {
        "creator": OLIVIA,
        "title": "Claim review: ambulance transport billed twice",
        "description": "Opened in error; the second line was a corrected resubmission.",
        "case_type": CLAIM,
        "priority": ROUTINE,
        "member_reference": "MBR-100893",
        "steps": [
            ("submit", OLIVIA, ""),
            ("reject", RAJ, "Not a duplicate. Second line replaces the first."),
        ],
    },
    # --- completed ---
    {
        "creator": OLIVIA,
        "title": "CT abdomen with contrast: authorization request",
        "description": "Imaging request from gastroenterology.",
        "case_type": PRIOR_AUTH,
        "priority": URGENT,
        "member_reference": "MBR-100051",
        "steps": [
            ("submit", OLIVIA, ""),
            ("approve", RAJ, "Meets imaging criteria."),
            ("complete", OMAR, "Provider and member notified."),
        ],
    },
    {
        # The longest path: sent back, corrected, approved, completed.
        "creator": OMAR,
        "title": "Overpayment on outpatient surgery claim",
        "description": "Claim paid at the inpatient rate; recovery proposed.",
        "case_type": CLAIM,
        "priority": ROUTINE,
        "member_reference": "MBR-100488",
        "steps": [
            ("submit", OMAR, ""),
            ("request_changes", RITA, "State the recovery amount basis."),
            ("submit", OMAR, "Added the fee schedule comparison."),
            ("approve", RITA, "Recovery calculation is correct."),
            ("complete", OMAR, "Recovery letter sent."),
        ],
    },
    {
        "creator": OLIVIA,
        "title": "Appeal of denied emergency room visit",
        "description": "Member appeals denial of an emergency visit coded as non-emergent.",
        "case_type": APPEAL,
        "priority": URGENT,
        "member_reference": "MBR-100776",
        "steps": [
            ("submit", OLIVIA, ""),
            ("approve", RITA, "Presenting symptoms meet the prudent layperson standard."),
            ("complete", OLIVIA, "Denial overturned; claim reprocessed."),
        ],
    },
]


class Command(BaseCommand):
    help = (
        "Create demo users, an admin superuser, and synthetic cases in every "
        "status. Safe to run repeatedly."
    )

    @transaction.atomic
    def handle(self, *args, **options):
        users = {}
        for username, first, last, reviewer in USERS:
            user, created = get_user_model().objects.get_or_create(
                username=username,
                defaults={"first_name": first, "last_name": last, "is_reviewer": reviewer},
            )
            if created:
                user.set_unusable_password()
                user.save()
            users[username] = user

        if not get_user_model().objects.filter(username=ADMIN_USERNAME).exists():
            get_user_model().objects.create_superuser(ADMIN_USERNAME, password=ADMIN_PASSWORD)

        if Case.objects.exists():
            self.stdout.write("Users ready; cases already exist, none added.")
            return

        for spec in CASES:
            fields = {k: v for k, v in spec.items() if k not in ("creator", "steps")}
            case = services.create_case(actor=users[spec["creator"]], **fields)
            for action, actor, note in spec["steps"]:
                services.apply_transition(
                    case_id=case.pk, action=action, actor=users[actor], note=note
                )

        self.stdout.write(
            self.style.SUCCESS(f"Created {len(USERS)} demo users and {len(CASES)} cases.")
        )
