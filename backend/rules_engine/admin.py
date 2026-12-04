"""Where staff configure the flow of a case.

Open a status to see and edit the actions that leave it. Changes apply to
running servers at once (see broadcast.py); no deploy is needed. Django
records who changed what in the admin's own history.

Cases themselves stay read-only in the admin (see cases/admin.py): the rules
are edited here, and cases only ever move by following them.
"""

from django.contrib import admin

from .models import Status, Transition


class OutgoingTransitionInline(admin.TabularInline):
    model = Transition
    fk_name = "source"
    extra = 0
    verbose_name = "action from this status"
    verbose_name_plural = "actions from this status"
    fields = [
        "action", "label", "target", "who_may_act",
        "creator_excluded", "note_required", "position",
    ]  # fmt: skip


@admin.register(Status)
class StatusAdmin(admin.ModelAdmin):
    list_display = [
        "label", "code", "position", "is_initial", "allows_editing", "leads_to",
    ]  # fmt: skip
    inlines = [OutgoingTransitionInline]

    def get_queryset(self, request):
        return super().get_queryset(request).prefetch_related("transitions_out__target")

    @admin.display(description="Leads to")
    def leads_to(self, status) -> str:
        targets = [transition.target.label for transition in status.transitions_out.all()]
        return ", ".join(targets) or "(final)"

    def get_readonly_fields(self, request, obj=None):
        # Cases and history hold the code as text; renaming it would orphan them.
        return ["code"] if obj else []

    def has_delete_permission(self, request, obj=None):
        # Existing cases may be in this status. Remove the transitions into
        # it instead, and no new case can reach it.
        return False


@admin.register(Transition)
class TransitionAdmin(admin.ModelAdmin):
    """Every transition in one list, for an overview of the whole flow."""

    list_display = [
        "label", "action", "source", "target", "who_may_act",
        "creator_excluded", "note_required",
    ]  # fmt: skip
    list_filter = ["source", "target", "who_may_act"]
    list_select_related = ["source", "target"]
