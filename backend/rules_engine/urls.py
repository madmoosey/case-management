from django.urls import path

from .views import WorkflowView

urlpatterns = [
    path("workflow/", WorkflowView.as_view(), name="workflow"),
]
