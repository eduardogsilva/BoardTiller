from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login, logout, update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import LoginView
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import Http404, HttpResponse, HttpResponseBadRequest
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy, ngettext
from django.views.decorators.http import require_POST

from accounts import emails, services, two_factor
from accounts.protection import check_attempts, check_form, get_refused_values, get_status
from accounts.attempts import mark_succeeded
from accounts.forms import (
    AddressForm, ChangeEmailForm, ChangePasswordForm, PreferencesForm, ResetPasswordForm, SignInCodeForm, SignInForm,
    SignUpForm,
)
from accounts.models import User
from accounts.sessions import end_other_sessions, end_session, get_active_sessions
from activity.services import record_account, set_fields
from boards.attachments import get_used_space
from boards.models import Board
from core.actor import Actor
from tenancy.models import Organization
from tenancy.services import create_account, delete_account

# Personal preferences are not part of the activity log.
RECORDED_FIELDS = ['name']
# The account of someone who entered the correct password, but still has to verify the address.
UNVERIFIED_KEY = 'unverified_user'
REQUEST_LIMIT_MESSAGE = gettext_lazy('Too many messages requested. Try again later.')


def sign_up(request):
    if request.user.is_authenticated:
        return redirect('home')
    if settings.EMAILS_ENABLED:
        services.delete_unverified_accounts()
    if not services.is_sign_up_open():
        return render(request, 'accounts/sign_up_closed.html', {'page_title': _('Create account')}, status=403)
    refusal = check_form(request, 'sign_up')
    form = SignUpForm(initial=get_refused_values(request)) if refusal else SignUpForm(request.POST or None)
    if form.is_valid():
        ip_address = Actor.from_request(request).ip_address
        with transaction.atomic():
            services.lock_first_account()
            if not services.is_sign_up_open():
                return redirect('sign_up')
            user = form.save()
            create_account(Actor(user=user, ip_address=ip_address), user)
        if services.needs_verification(user):
            request.session[UNVERIFIED_KEY] = str(user.uuid)
            if not services.request_verification(request, user, ip_address):
                messages.error(request, REQUEST_LIMIT_MESSAGE)
            return redirect('unverified_email')
        login(request, user)
        messages.success(request, _('Welcome to BoardTiller. Create your first board to get started.'))
        return redirect('home')
    return render(
        request, 'accounts/sign_up.html', {'form': form, 'page_title': _('Create account')}, status=get_status(request))


def unverified_email(request):
    """Resends the message or corrects the address. Only for who entered the password of the account."""
    user = User.objects.filter(uuid=request.session.get(UNVERIFIED_KEY), email_verified_at__isnull=True).first()
    if user is None or not settings.EMAILS_ENABLED:
        return redirect('login')
    form = AddressForm(request.POST if 'email' in request.POST else None, initial={'email': user.email})
    if request.method == 'POST' and (form.is_valid() or not form.is_bound):
        if form.is_bound:
            user.email = form.cleaned_data['email']
            user.save()
        if services.request_verification(request, user, Actor.from_request(request).ip_address):
            messages.success(request, _('Message sent.'))
        else:
            messages.error(request, REQUEST_LIMIT_MESSAGE)
        return redirect('unverified_email')
    return render(request, 'accounts/unverified_email.html', {
        'form': form, 'address': user.email, 'page_title': _('Verify your email address')})


def verify_email(request, token):
    """The address is verified by the button, because some email services open the links to scan them."""
    user, address = services.read_verification(token)
    if user and request.method == 'POST':
        user = services.verify_email(
            Actor(user=user, ip_address=Actor.from_request(request).ip_address), user, address)
        messages.success(request, _('Email address verified.'))
        # The password was entered in this browser, so there is no need to ask for it again.
        if request.session.get(UNVERIFIED_KEY) == str(user.uuid) and not request.user.is_authenticated:
            login(request, user)
            record_account(Actor.from_request(request), 'signed_in', user)
        return redirect('home')
    return render(request, 'accounts/verify_email.html', {
        'is_valid': bool(user), 'address': address, 'page_title': _('Verify your email address')})


class SignInView(LoginView):
    template_name = 'accounts/sign_in.html'
    authentication_form = SignInForm
    redirect_authenticated_user = True
    extra_context = {'page_title': gettext_lazy('Sign in')}

    def get_context_data(self, **kwargs):
        return super().get_context_data(
            has_recovery=settings.EMAILS_ENABLED, has_sign_up=services.is_sign_up_open(), **kwargs)

    def post(self, request, *args, **kwargs):
        """The password is only checked if the form is accepted."""
        if check_form(request, 'sign_in'):
            form = SignInForm(request, initial=get_refused_values(request))
            return self.render_to_response(self.get_context_data(form=form), status=get_status(request))
        return super().post(request, *args, **kwargs)

    def form_valid(self, form):
        user = form.get_user()
        mark_succeeded(self.request)
        if services.needs_verification(user):
            self.request.session[UNVERIFIED_KEY] = str(user.uuid)
            return redirect('unverified_email')
        if settings.EMAIL_2FA_ENABLED:
            two_factor.remember_password(self.request, user, self.get_success_url())
            two_factor.send_code(user)
            return redirect('sign_in_code')
        response = super().form_valid(form)
        record_account(Actor.from_request(self.request), 'signed_in', form.get_user())
        return response

    def form_invalid(self, form):
        username = form.data.get('username', '').lower()
        user = User.objects.filter(username=username, kind=User.Kind.PERSON).first()
        record_account(Actor.from_request(self.request), 'sign_in_failed', user)
        return super().form_invalid(form)


def sign_in_code(request):
    """The second step of the sign-in, only for who entered the correct password in this browser."""
    user = two_factor.get_waiting_user(request)
    if user is None or request.user.is_authenticated:
        return redirect('login')
    form = SignInCodeForm()
    if request.method == 'POST' and 'code' not in request.POST:
        if two_factor.send_code(user):
            messages.success(request, _('Code sent.'))
        else:
            messages.error(request, REQUEST_LIMIT_MESSAGE)
        return redirect('sign_in_code')
    if request.method == 'POST' and not check_attempts(request):
        form = SignInCodeForm(request.POST)
        if form.is_valid():
            refusal = two_factor.check_code(user, form.cleaned_data['code'])
            if not refusal:
                mark_succeeded(request)
                next_url = request.session.pop(two_factor.SESSION_KEY)['next']
                login(request, user)
                record_account(Actor.from_request(request), 'signed_in', user)
                return redirect(next_url)
            record_account(Actor(user=user, ip_address=Actor.from_request(request).ip_address), 'code_refused', user)
            if refusal == two_factor.TOO_MANY:
                del request.session[two_factor.SESSION_KEY]
                messages.error(request, refusal)
                return redirect('login')
            form.add_error('code', refusal)
    return render(request, 'accounts/sign_in_code.html', {
        'form': form, 'address': two_factor.mask_address(user.email), 'page_title': _('Enter the code')},
        status=get_status(request))


def recover_password(request):
    if not settings.EMAILS_ENABLED:
        return redirect('login')
    refusal = check_form(request, 'recovery')
    form = AddressForm(initial=get_refused_values(request)) if refusal else AddressForm(request.POST or None)
    if form.is_valid():
        if services.request_recovery(request, form.cleaned_data['email'], Actor.from_request(request).ip_address):
            # The same answer for any address, so it does not reveal which ones have an account.
            messages.success(request, _('If the address has an account, a message was sent to it.'))
            return redirect('login')
        form.add_error(None, REQUEST_LIMIT_MESSAGE)
    return render(
        request, 'accounts/recover_password.html', {'form': form, 'page_title': _('Reset password')},
        status=get_status(request))


def reset_password(request, user_uuid, token):
    user = services.read_recovery(user_uuid, token) if settings.EMAILS_ENABLED else None
    form = ResetPasswordForm(user, request.POST or None) if user else None
    if form and form.is_valid():
        services.reset_password(
            Actor(user=user, ip_address=Actor.from_request(request).ip_address), user,
            form.cleaned_data['new_password1'])
        messages.success(request, _('Password changed. Sign in with the new password.'))
        return redirect('login')
    return render(request, 'accounts/reset_password.html', {'form': form, 'page_title': _('Reset password')})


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
    return render(request, 'accounts/preferences.html', {
        'form': form, 'sessions': get_active_sessions(user), 'current_session': request.session.session_key,
        'page_title': _('Account'), 'used_space': get_used_space(user.tenant),
        'total_space': settings.ATTACHMENTS_ACCOUNT_BYTES,
    })


@require_POST
@login_required
def session_end(request, session_uuid):
    with transaction.atomic():
        if not end_session(request.user, session_uuid, request.session.session_key):
            raise Http404
        record_account(Actor.from_request(request), 'ended_session', request.user)
    messages.success(request, _('Session ended.'))
    return redirect('preferences')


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
def change_email(request):
    user = User.objects.get(uuid=request.user.uuid)
    form = ChangeEmailForm(user, request.POST or None)
    if form.is_valid():
        if services.change_email(request, Actor.from_request(request), user, form.cleaned_data['email']):
            messages.success(request, _('Open the link sent to the new address to complete the change.')
                             if settings.EMAILS_ENABLED else _('Email address changed.'))
            return redirect('preferences')
        form.add_error(None, REQUEST_LIMIT_MESSAGE)
    return render(request, 'generic_form.html', {
        'form': form, 'page_title': _('Change email address'), 'cancel_url': reverse('preferences'),
    })


@login_required
def change_password(request):
    form = ChangePasswordForm(request.user, request.POST or None)
    if form.is_valid():
        with transaction.atomic():
            form.save()
            record_account(Actor.from_request(request), 'password_changed', request.user)
            emails.send_password_notice(request.user)
        update_session_auth_hash(request, request.user)
        end_other_sessions(request.user, request.session.session_key)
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
