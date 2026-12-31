import nh3
from django.utils.safestring import mark_safe
from markdown_it import MarkdownIt

ALLOWED_TAGS = {
    'a', 'blockquote', 'br', 'code', 'del', 'em', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'hr', 'li', 'ol', 'p', 'pre', 's',
    'strong', 'table', 'tbody', 'td', 'th', 'thead', 'tr', 'ul',
}
parser = MarkdownIt('commonmark', {'html': False, 'breaks': True}).enable(['table', 'strikethrough'])


def render_markdown(text):
    """Safe HTML: raw HTML is escaped by the parser and the result is limited to the allowed tags.

    Images are left out, because an external image would reveal who opens the card.
    """
    html = nh3.clean(
        parser.render(text or ''), tags=ALLOWED_TAGS, attributes={'a': {'href', 'title'}},
        url_schemes={'http', 'https', 'mailto'}, link_rel='noopener noreferrer nofollow',
        set_tag_attribute_values={'a': {'target': '_blank'}},
    )
    return mark_safe(html)
