from django.urls import path
from rest_framework.routers import DefaultRouter

from .views import CaseViewSet, DemoUserList, HealthView

router = DefaultRouter()
router.register("cases", CaseViewSet, basename="case")

urlpatterns = [
    path("health/", HealthView.as_view(), name="health"),
    path("demo-users/", DemoUserList.as_view(), name="demo-users"),
    *router.urls,
]
