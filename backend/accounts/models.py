from django.contrib.auth.models import AbstractUser
from django.db import models


class User(AbstractUser):
    """Django's standard user, plus the one role this service has.

    The role is a column on the user rather than membership of a group, so
    checking it costs no query: every request already has its user loaded.
    """

    is_reviewer = models.BooleanField(
        "reviewer",
        default=False,
        help_text="May take workflow actions that are restricted to reviewers.",
    )
