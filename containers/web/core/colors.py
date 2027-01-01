from django.utils.translation import gettext_lazy as _

COLOR_CHOICES = [
    ('blue', _('Blue')),
    ('azure', _('Azure')),
    ('indigo', _('Indigo')),
    ('purple', _('Purple')),
    ('pink', _('Pink')),
    ('red', _('Red')),
    ('orange', _('Orange')),
    ('yellow', _('Yellow')),
    ('lime', _('Lime')),
    ('green', _('Green')),
    ('teal', _('Teal')),
    ('cyan', _('Cyan')),
]
DEFAULT_COLOR = 'teal'
# Each color is easy to tell apart from the previous ones.
SUGGESTION_ORDER = [
    'teal', 'orange', 'purple', 'green', 'pink', 'blue', 'yellow', 'red', 'cyan', 'indigo', 'lime', 'azure',
]
