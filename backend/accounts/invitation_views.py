from django.conf import settings
from django.core.exceptions import ValidationError
from django.http import Http404
from django.shortcuts import render, redirect
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods

from .invitation_forms import OrganizationActivationForm
from .organization_invitation import accept_invitation


@never_cache
@sensitive_post_parameters('code', 'password', 'confirm_password')
@csrf_protect
@require_http_methods(['GET', 'POST'])
def activate_organization_admin(request):
    if not settings.PLATFORM_ADMIN_ENABLED:
        raise Http404
    form = OrganizationActivationForm(request.POST if request.method == 'POST' else None)
    if request.method == 'POST' and form.is_valid():
        try:
            accept_invitation(code=form.cleaned_data['code'], password=form.cleaned_data['password'])
        except ValidationError as exc:
            form.add_error(None, exc)
        else:
            request.session['organization_admin_activated'] = True
            return redirect('organization-admin-activated')
    return render(request, 'accounts/organization_activation.html', {'form': form})


@never_cache
@require_http_methods(['GET'])
def organization_admin_activated(request):
    if not settings.PLATFORM_ADMIN_ENABLED:
        raise Http404
    if not request.session.pop('organization_admin_activated', False):
        return redirect('organization-admin-activate')
    return render(request, 'accounts/organization_activation.html', {'activated': True, 'login_url': settings.FRONTEND_BASE_URL.rstrip('/') + '/login'})
