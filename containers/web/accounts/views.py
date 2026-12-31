from django.contrib import messages
from django.contrib.auth import login, logout, update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import LoginView
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import HttpResponse, HttpResponseBadRequest
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy, ngettext
from django.views.decorators.http import require_POST

from accounts.forms import ChangePasswordForm, PreferencesForm, SignInForm, SignUpForm
from accounts.models import User
from activity.services import record_account, set_fields
from boards.models import Board
from core.actor import Actor
from tenancy.models import Organization
from tenancy.services import create_account, delete_account

# Personal preferences are not part of the activity log.
RECORDED_FIELDS = ['name', 'email']


def sign_up(request):
    if request.user.is_authenticated:
        return redirect('home')
    form = SignUpForm(request.POST or None)
    if form.is_valid():
        with transaction.atomic():
            user = form.save()
            create_account(Actor(user=user, ip_address=Actor.from_request(request).ip_address), user)
        login(request, user)
        messages.success(request, _('Welcome to BoardTiller. Create your first board to get started.'))
        return redirect('home')
    return render(request, 'accounts/sign_up.html', {'form': form, 'page_title': _('Create account')})


class SignInView(LoginView):
    template_name = 'accounts/sign_in.html'
    authentication_form = SignInForm
    redirect_authenticated_user = True
    extra_context = {'page_title': gettext_lazy('Sign in')}

    def form_valid(self, form):
        response = super().form_valid(form)
        record_account(Actor.from_request(self.request), 'signed_in', form.get_user())
        return response

    def form_invalid(self, form):
        username = form.data.get('username', '').lower()
        user = User.objects.filter(username=username, kind=User.Kind.PERSON).first()
        record_account(Actor.from_request(self.request), 'sign_in_failed', user)
        return super().form_invalid(form)


@require_POST
@login_required
def sign_out(request):
    record_account(Actor.from_request(request), 'signed_out', request.user)
    logout(request)
    return redirect('login')


@login_required
def preferences(request):
    user = User.objects.get(uuid=request.user.uuid)
    form = PreferencesForm(request.POST or None, instance=User.objects.get(uuid=request.user.uuid))
    if form.is_valid():
        with transaction.atomic():
            changes = set_fields(user, form.cleaned_data)
            user.save()
            recorded = [change for change in changes if change['field'] in RECORDED_FIELDS]
            if recorded:
                record_account(Actor.from_request(request), 'updated', user, recorded)
        messages.success(request, _('Preferences saved.'))
        return redirect('preferences')
    return render(request, 'accounts/preferences.html', {'form': form, 'page_title': _('Account')})


@require_POST
@login_required
def save_display_option(request):
    """Saves the theme or the language chosen in the menu bar."""
    user = User.objects.get(uuid=request.user.uuid)
    names = [name for name in ('theme', 'language') if name in request.POST]
    for name in names:
        setattr(user, name, request.POST[name])
    try:
        user.clean_fields(exclude=[field.name for field in User._meta.fields if field.name not in names])
    except ValidationError:
        return HttpResponseBadRequest()
    user.save(update_fields=[*names, 'updated'])
    if request.headers.get('HX-Request') == 'true':
        return HttpResponse(status=204)
    page = request.POST.get('next', '')
    is_safe = url_has_allowed_host_and_scheme(page, allowed_hosts={request.get_host()}, require_https=request.is_secure())
    return redirect(page if is_safe else 'home')


@login_required
def change_password(request):
    form = ChangePasswordForm(request.user, request.POST or None)
    if form.is_valid():
        with transaction.atomic():
            form.save()
            record_account(Actor.from_request(request), 'password_changed', request.user)
        update_session_auth_hash(request, request.user)
        messages.success(request, _('Password changed.'))
        return redirect('preferences')
    return render(request, 'generic_form.html', {
        'form': form, 'page_title': _('Change password'), 'cancel_url': reverse('preferences'),
    })


@login_required
def account_delete(request):
    if request.method == 'POST':
        try:
            delete_account(Actor.from_request(request), request.user)
        except ValidationError as error:
            messages.error(request, error.messages[0])
            return redirect('preferences')
        logout(request)
        messages.success(request, _('Account deleted.'))
        return redirect('login')
    organizations = Organization.objects.filter(tenant=request.user.tenant).count()
    boards = Board.objects.filter(tenant=request.user.tenant).count()
    consequences = [ngettext(
        '%(count)d organization will be deleted.', '%(count)d organizations will be deleted.', organizations,
    ) % {'count': organizations}]
    if boards:
        consequences.append(ngettext(
            '%(count)d board will be deleted.', '%(count)d boards will be deleted.', boards) % {'count': boards})
    return render(request, 'generic_delete_confirmation.html', {
        'object_type': _('Account'), 'object_name': str(request.user), 'cancel_url': reverse('preferences'),
        'consequences': consequences,
    })
