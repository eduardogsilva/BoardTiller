"""Ready-made automations, adapted to the columns of the board. They open the form filled in, to be reviewed."""

from django.utils.translation import gettext as _

from automations.models import Automation


def get_suggestions(board):
    columns = list(board.columns.filter(archived_at=None))
    last = str(columns[-1].uuid) if columns else ''
    found = {
        'weekly_report': (Automation.Type.SCHEDULE, _('Email the cards due in the week'), {
            'trigger': {'every': 'week', 'weekday': 'monday', 'time': '08:00'},
            'conditions': {'due': 'week', 'status': 'open'},
            'actions': [{'type': 'email_report', 'recipient': 'everyone'}]}),
        'archive_completed': (Automation.Type.SCHEDULE, _('Archive the completed cards every Friday'), {
            'trigger': {'every': 'week', 'weekday': 'friday', 'time': '18:00'}, 'conditions': {'status': 'completed'},
            'actions': [{'type': 'archive_card'}]}),
        'overdue_comment': (Automation.Type.DUE, _('Comment on overdue cards'), {
            'trigger': {'when': 'after', 'number': 1, 'time': '09:00'},
            'actions': [{'type': 'comment', 'text': _('This card was due on {due_date}.')}]}),
        'take_card': (Automation.Type.CARD_BUTTON, _('Assign the card to me'), {
            'actions': [{'type': 'assign', 'member': 'starter'}]}),
        'postpone': (Automation.Type.CARD_BUTTON, _('Postpone to next Monday'), {
            'actions': [{'type': 'set_due', 'day': 'monday'}]}),
    }
    if len(columns) > 1:
        found = {
            'complete_last': (Automation.Type.RULE, _('Complete the cards that enter "%(column)s"') % {
                'column': columns[-1].name}, {
                    'trigger': {'type': 'column_entered', 'column': last}, 'actions': [{'type': 'complete_card'}]}),
            'reopen_last': (Automation.Type.RULE, _('Reopen the cards that leave "%(column)s"') % {
                'column': columns[-1].name}, {
                    'trigger': {'type': 'column_left', 'column': last}, 'actions': [{'type': 'reopen_card'}]}),
            **found,
        }
    return {key: {'type': type, 'name': name[:100], **values} for key, (type, name, values) in found.items()}
