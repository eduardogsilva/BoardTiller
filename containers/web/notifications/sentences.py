from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import gettext as _
from django.utils.translation import ngettext

from activity.sentences import describe, translate_author
from notifications.models import Kind


def describe_notification(notification):
    """One sentence in the current language, which begins with the name of the author of the change."""
    if notification.kind == Kind.AUTOMATION:
        return notification.message
    if notification.kind == Kind.INTEGRATION:
        integration = notification.integration
        # The warnings are created by a module that uses the notifications.
        from integrations.notices import Notice
        return Notice(notification.message).label % {
            'name': integration, 'date': date_format(integration.expires_at, 'SHORT_DATE_FORMAT')
            if integration.expires_at else ''}
    card = notification.card.title
    if notification.kind == Kind.DUE:
        days = (notification.due_date - timezone.localdate()).days
        values = {'card': card, 'date': date_format(notification.due_date, 'SHORT_DATE_FORMAT')}
        if days == 1:
            return _('"%(card)s" is due tomorrow.') % values
        return (_('"%(card)s" is due today.') if days == 0 else _('"%(card)s" was due on %(date)s.')) % values
    entry = notification.entry
    name = translate_author(entry.user_name)
    values = {'name': name, 'card': card}
    if notification.kind == Kind.ASSIGNED:
        return _('%(name)s assigned you to "%(card)s".') % values
    if notification.kind == Kind.MENTION:
        return _('%(name)s mentioned you on "%(card)s".') % values
    if notification.kind == Kind.DECISION:
        return _('%(name)s requested a decision on "%(card)s".') % values
    sentence = f'{name} {describe(entry)}.'
    others = notification.total - 1
    if others:
        sentence += ' ' + ngettext(
            '%(count)d more change.', '%(count)d more changes.', others) % {'count': others}
    return sentence


def get_excerpt(notification):
    """The beginning of the comment, for comments and mentions, or the question of a decision request."""
    entry = notification.entry
    field = 'decision_request' if notification.kind == Kind.DECISION else 'text'
    if entry is None or field == 'text' and entry.object_type != 'comment':
        return ''
    text = next((change.get('after', '') for change in entry.changes if change['field'] == field), '')
    text = ' '.join(text.split())
    return text if len(text) <= 200 else f'{text[:197]}...'
