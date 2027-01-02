"""Turns activity entries into sentences for the interface."""

from django.utils.html import conditional_escape, format_html
from django.utils.safestring import mark_safe
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

OBJECT_TYPES = {
    'organization': gettext_lazy('organization'),
    'roleassignment': gettext_lazy('access'),
    'invitation': gettext_lazy('invitation'),
    'assistant': gettext_lazy('assistant'),
    'integration': gettext_lazy('integration'),
    'apikey': gettext_lazy('API key'),
    'connection': gettext_lazy('connected application'),
    'board': gettext_lazy('board'),
    'column': gettext_lazy('column'),
    'card': gettext_lazy('card'),
    'label': gettext_lazy('label'),
    'epic': gettext_lazy('epic'),
    'sprint': gettext_lazy('sprint'),
    'automation': gettext_lazy('automation'),
    'checklist': gettext_lazy('checklist'),
    'checklistitem': gettext_lazy('checklist item'),
    'comment': gettext_lazy('comment'),
    'attachment': gettext_lazy('attachment'),
    'table': gettext_lazy('table'),
    'tablecolumn': gettext_lazy('table column'),
    'tablerow': gettext_lazy('table row'),
    'user': gettext_lazy('account'),
}
# With the article, which in some languages depends on the noun.
NAMED_OBJECTS = {
    'organization': gettext_lazy('the organization'),
    'assistant': gettext_lazy('the assistant'),
    'integration': gettext_lazy('the integration'),
    'apikey': gettext_lazy('the API key'),
    'connection': gettext_lazy('the application'),
    'board': gettext_lazy('the board'),
    'automation': gettext_lazy('the automation'),
    'column': gettext_lazy('the column'),
    'card': gettext_lazy('the card'),
    'label': gettext_lazy('the label'),
    'epic': gettext_lazy('the epic'),
    'sprint': gettext_lazy('the sprint'),
    'checklist': gettext_lazy('the checklist'),
}
# Their sentences mention the card that contains them.
CARD_PARTS = {'comment', 'attachment', 'checklistitem', 'table', 'tablecolumn', 'tablerow'}
PHOTO_PREFIX = 'Photo by '
AUTOMATION_PREFIX = 'Automation: '
ACTIONS = {
    'created': gettext_lazy('Created'),
    'updated': gettext_lazy('Updated'),
    'moved': gettext_lazy('Moved'),
    'reordered': gettext_lazy('Reordered'),
    'archived': gettext_lazy('Archived'),
    'restored': gettext_lazy('Restored'),
    'deleted': gettext_lazy('Deleted'),
    'shared': gettext_lazy('Shared'),
    'unshared': gettext_lazy('Removed access'),
    'started': gettext_lazy('Started'),
    'completed': gettext_lazy('Completed'),
    'revoked': gettext_lazy('Revoked'),
    'regenerated': gettext_lazy('Replaced the key'),
    'connected': gettext_lazy('Connected'),
    'invited': gettext_lazy('Invited'),
    'resent': gettext_lazy('Resent'),
    'canceled': gettext_lazy('Canceled'),
    'accepted': gettext_lazy('Accepted'),
    'transfer_requested': gettext_lazy('Requested transfer'),
    'transfer_canceled': gettext_lazy('Canceled transfer'),
    'transfer_declined': gettext_lazy('Declined transfer'),
    'transferred': gettext_lazy('Transferred'),
    'signed_up': gettext_lazy('Signed up'),
    'signed_in': gettext_lazy('Signed in'),
    'signed_out': gettext_lazy('Signed out'),
    'ended_session': gettext_lazy('Ended a session'),
    'sign_in_failed': gettext_lazy('Failed sign-in'),
    'code_refused': gettext_lazy('Refused sign-in code'),
    'password_changed': gettext_lazy('Changed password'),
    'password_reset': gettext_lazy('Password reset'),
    'email_verified': gettext_lazy('Verified email address'),
}


def translate_author(name):
    """People have their own names. The system and the automations are stored in English."""
    if name.startswith(AUTOMATION_PREFIX):
        return _('Automation: %(name)s') % {'name': name.removeprefix(AUTOMATION_PREFIX)}
    return _(name) if name == 'Unknown user' else name


def get_change(entry, field, key):
    return next((change.get(key, '') for change in entry.changes if change['field'] == field), '')


def translate_background(value):
    """The stored name of a background, in the language of the reader."""
    if value.startswith(PHOTO_PREFIX):
        return _('Photo by %(name)s') % {'name': value.removeprefix(PHOTO_PREFIX)}
    return _(value) if value else ''


def get_field_name(change):
    """Labels are stored capitalized, and the names of the fields are translated in lowercase."""
    if change['field'].startswith(('cell:', 'column:')):
        return change['label']
    return _(change['label'][:1].lower() + change['label'][1:])


def get_values(entry):
    role = get_change(entry, 'role', 'after')
    return {
        'name': entry.object_name, 'object': NAMED_OBJECTS.get(entry.object_type, entry.object_type),
        'parent': entry.parent_name, 'column': get_change(entry, 'column', 'after'),
        'role': _(role) if role else '', 'owner': get_change(entry, 'owner', 'after'), 'place': entry.board_name or (
            entry.organization.name if entry.organization else ''),
        'fields': ', '.join(get_field_name(change) for change in entry.changes),
        'background': translate_background(get_change(entry, 'background', 'after')),
    }


def describe_html(entry, opens_dialog=False):
    """The same sentence as HTML, with links to what it mentions. The links come from add_links()."""
    values = {key: conditional_escape(value) for key, value in get_values(entry).items()}
    if entry.card_url:
        key = 'parent' if entry.object_type in CARD_PARTS else 'name'
        template = '<a href="{}" data-dialog>{}</a>' if opens_dialog else '<a href="{}">{}</a>'
        values[key] = format_html(template, entry.card_url, values[key])
    # These are whole pages, which must not open inside the dialog of the history.
    for key, url in (('name', entry.object_url), ('place', entry.place_url)):
        if url:
            values[key] = format_html('<a href="{}" hx-boost="false">{}</a>', url, values[key])
    return mark_safe(describe(entry, values))


def describe(entry, values=None):
    """The action in one sentence, without the name of the author."""
    values = values or get_values(entry)
    if entry.object_type == 'user':
        return {
            'signed_up': _('signed up'),
            'signed_in': _('signed in'),
            'signed_out': _('signed out'),
            'ended_session': _('ended another session'),
            'sign_in_failed': _('failed to sign in'),
            'code_refused': _('entered an invalid sign-in code'),
            'password_changed': _('changed the password'),
            'password_reset': _('reset the password'),
            'email_verified': _('verified the email address'),
        }.get(entry.action, _('updated the account'))
    if entry.object_type == 'organization' and entry.action.startswith('transfer'):
        return {
            'transfer_requested': _('requested the transfer of the organization "%(name)s" to %(owner)s'),
            'transfer_canceled': _('canceled the transfer of the organization "%(name)s"'),
            'transfer_declined': _('declined the transfer of the organization "%(name)s"'),
        }.get(entry.action, _('accepted the transfer of the organization "%(name)s"')) % values
    if entry.object_type == 'roleassignment':
        return {
            'shared': _('gave %(name)s the %(role)s role in "%(place)s"'),
            'updated': _('changed the role of %(name)s in "%(place)s" to %(role)s'),
        }.get(entry.action, _('removed the access of %(name)s to "%(place)s"')) % values
    if entry.object_type == 'invitation':
        if entry.action == 'invited':
            return (_('invited %(name)s to "%(place)s"') if values['place']
                    else _('invited %(name)s to create an account')) % values
        if entry.action == 'accepted':
            return (_('accepted the invitation to "%(place)s"') if values['place']
                    else _('accepted an invitation')) % values
        return {
            'resent': _('resent the invitation to %(name)s'),
        }.get(entry.action, _('canceled the invitation to %(name)s')) % values
    if entry.object_type == 'comment':
        return {
            'created': _('commented on "%(parent)s"'),
            'updated': _('edited a comment on "%(parent)s"'),
        }.get(entry.action, _('deleted a comment on "%(parent)s"')) % values
    if entry.object_type == 'checklistitem':
        completed = get_change(entry, 'completed', 'after')
        if entry.action == 'updated' and completed:
            return (_('completed "%(name)s" on "%(parent)s"') if completed == 'Yes'
                    else _('reopened "%(name)s" on "%(parent)s"')) % values
        return {
            'created': _('added "%(name)s" to a checklist on "%(parent)s"'),
            'updated': _('updated "%(name)s" on "%(parent)s"'),
        }.get(entry.action, _('removed "%(name)s" from a checklist on "%(parent)s"')) % values
    if entry.object_type == 'attachment':
        return (_('attached "%(name)s" to "%(parent)s"') if entry.action == 'created'
                else _('deleted the attachment "%(name)s" from "%(parent)s"')) % values
    if entry.object_type == 'table':
        return {
            'created': _('added a table to "%(parent)s"'),
            'updated': _('updated the table of "%(parent)s" (%(fields)s)'),
        }.get(entry.action, _('deleted the table of "%(parent)s"')) % values
    if entry.object_type == 'tablecolumn':
        return {
            'created': _('added the column "%(name)s" to the table of "%(parent)s"'),
            'updated': _('updated the column "%(name)s" in the table of "%(parent)s" (%(fields)s)'),
            'reordered': _('moved the column "%(name)s" in the table of "%(parent)s"'),
        }.get(entry.action, _('deleted the column "%(name)s" from the table of "%(parent)s"')) % values
    if entry.object_type == 'tablerow':
        return {
            'created': _('added the row "%(name)s" to the table of "%(parent)s"'),
            'updated': _('updated the row "%(name)s" in the table of "%(parent)s" (%(fields)s)'),
        }.get(entry.action, _('deleted the row "%(name)s" from the table of "%(parent)s"')) % values
    if entry.object_type == 'card':
        if entry.action == 'created' and values['column']:
            return _('created the card "%(name)s" in %(column)s') % values
        if entry.action == 'moved':
            return _('moved the card "%(name)s" to %(column)s') % values
        completed = get_change(entry, 'completed', 'after')
        if entry.action == 'updated' and completed and len(entry.changes) == 1:
            return (_('completed the card "%(name)s"') if completed == 'Yes'
                    else _('reopened the card "%(name)s"')) % values
    if entry.object_type == 'board' and entry.action == 'updated' and [
            change['field'] for change in entry.changes] == ['background']:
        return (_('changed the background of the board "%(name)s" to %(background)s') if values['background']
                else _('removed the background of the board "%(name)s"')) % values
    return {
        'created': _('created %(object)s "%(name)s"'),
        'updated': _('updated %(object)s "%(name)s" (%(fields)s)'),
        'moved': _('moved %(object)s "%(name)s"'),
        'reordered': _('reordered %(object)s "%(name)s"'),
        'archived': _('archived %(object)s "%(name)s"'),
        'restored': _('restored %(object)s "%(name)s"'),
        'started': _('started %(object)s "%(name)s"'),
        'completed': _('completed %(object)s "%(name)s"'),
        'revoked': _('revoked %(object)s "%(name)s"'),
        'regenerated': _('replaced the key of %(object)s "%(name)s"'),
        'connected': _('connected %(object)s "%(name)s"'),
    }.get(entry.action, _('deleted %(object)s "%(name)s"')) % values
