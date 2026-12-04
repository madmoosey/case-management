from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as DjangoUserAdmin

from .models import User


@admin.register(User)
class UserAdmin(DjangoUserAdmin):
    """Django's user admin, with the reviewer role added."""

    list_display = [*DjangoUserAdmin.list_display, "is_reviewer"]
    list_filter = [*DjangoUserAdmin.list_filter, "is_reviewer"]
    fieldsets = [*DjangoUserAdmin.fieldsets, ("Case review", {"fields": ["is_reviewer"]})]
