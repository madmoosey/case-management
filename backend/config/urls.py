from django.contrib import admin
from django.urls import include, path

# Shown in the admin's header, in the browser tab, and above its home page.
admin.site.site_header = "Case Management Demo"
admin.site.site_title = "Case Management Demo"
admin.site.index_title = "Administration"

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/", include("cases.urls")),
    path("api/", include("rules_engine.urls")),
]
