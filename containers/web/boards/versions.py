"""Earlier texts of a card description. They come from the activity log, which keeps the text before and after each
change."""

import re
from difflib import SequenceMatcher

from django.db.models import Q

from activity.queries import get_visible_entries
from activity.sentences import get_change

MAX_COMPARED_WORDS = 2000


def get_versions(user, card):
    """The entries that changed the description, starting with the newest. Each one has its text."""
    entries = get_visible_entries(user, card, Q(object_uuid=card.uuid)).filter(
        changes__contains=[{'field': 'description'}])
    versions = list(entries)
    for version in versions:
        version.text = get_change(version, 'description', 'after')
    return versions


def compare_words(before, after):
    """The parts of two texts, as pairs of whether the part changed and its text."""
    words_before, words_after = re.split(r'(\s+)', before), re.split(r'(\s+)', after)
    if max(len(words_before), len(words_after)) > MAX_COMPARED_WORDS:
        return [(True, before)], [(True, after)]
    removed, added = [], []
    for tag, start, end, new_start, new_end in SequenceMatcher(
            None, words_before, words_after, autojunk=False).get_opcodes():
        if start != end:
            removed.append((tag != 'equal', ''.join(words_before[start:end])))
        if new_start != new_end:
            added.append((tag != 'equal', ''.join(words_after[new_start:new_end])))
    return removed, added


def compare(before, after):
    """The differences between two texts, in blocks of whole lines."""
    lines_before, lines_after = before.splitlines(), after.splitlines()
    blocks = []
    for tag, start, end, new_start, new_end in SequenceMatcher(None, lines_before, lines_after).get_opcodes():
        old, new = '\n'.join(lines_before[start:end]), '\n'.join(lines_after[new_start:new_end])
        if tag == 'equal':
            blocks.append({'kind': 'equal', 'parts': [(False, old)]})
        elif tag == 'replace':
            removed, added = compare_words(old, new)
            blocks.extend([{'kind': 'removed', 'parts': removed}, {'kind': 'added', 'parts': added}])
        elif tag == 'delete':
            blocks.append({'kind': 'removed', 'parts': [(False, old)]})
        else:
            blocks.append({'kind': 'added', 'parts': [(False, new)]})
    return blocks
