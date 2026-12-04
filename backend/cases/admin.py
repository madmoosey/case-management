from django.contrib import admin

from .models import Case, CaseEvent


class ReadOnlyAdmin(admin.ModelAdmin):
    """The admin is for inspection. Changing a case here would bypass the
    workflow rules and leave no history, so writes are disabled."""

    # On large tables, an exact row count for the pager is a full scan.
    show_full_result_count = False

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Case)
class CaseAdmin(ReadOnlyAdmin):
    list_display = ["reference", "title", "case_type", "status", "created_by", "created_at"]
    list_filter = ["status"]
    list_select_related = ["created_by"]


@admin.register(CaseEvent)
class CaseEventAdmin(ReadOnlyAdmin):
    list_display = ["case", "action", "from_status", "to_status", "actor", "created_at"]
    list_select_related = ["case", "actor"]
