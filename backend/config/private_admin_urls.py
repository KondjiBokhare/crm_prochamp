from django.contrib import admin
from django.urls import path
from accounts.platform_admin import platform_site
from accounts.platform_security import platform_security_site

urlpatterns = [
    path('admin/', admin.site.urls),
    path('platform-admin/', platform_site.urls),
    path('platform-security/', platform_security_site.urls),
]
