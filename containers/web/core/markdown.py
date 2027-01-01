import re
from html import escape

import nh3
from django.utils.safestring import mark_safe
from markdown_it import MarkdownIt
from markdown_it.token import Token

ALLOWED_TAGS = {
    'a', 'blockquote', 'br', 'code', 'del', 'em', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'hr', 'input', 'li', 'ol', 'p', 'pre', 's',
    'strong', 'table', 'tbody', 'td', 'th', 'thead', 'tr', 'ul',
}
ADDRESS = re.compile(r'https?://[^\s<>"]+[^\s<>"\'.,;:!?)\]*_]')
TASK = re.compile(r'\[([ xX])] ')


def add_links(state):
    """Turns the addresses written in the text into links."""
    for block in state.tokens:
        if block.type != 'inline':
            continue
        children = []
        depth = 0
        for token in block.children:
            depth += token.nesting if token.type in ('link_open', 'link_close') else 0
            if token.type != 'text' or depth:
                children.append(token)
                continue
            position = 0
            for match in ADDRESS.finditer(token.content):
                children += [
                    Token('text', '', 0, content=token.content[position:match.start()]),
                    Token('link_open', 'a', 1, attrs={'href': match.group()}),
                    Token('text', '', 0, content=match.group()), Token('link_close', 'a', -1)]
                position = match.end()
            children.append(Token('text', '', 0, content=token.content[position:]))
        block.children = children


def add_tasks(state):
    """Displays list items that start with [ ] or [x] as checkboxes."""
    for item, paragraph, block in zip(state.tokens, state.tokens[1:], state.tokens[2:]):
        if item.type != 'list_item_open' or block.type != 'inline' or not block.children:
            continue
        match = TASK.match(block.children[0].content) if block.children[0].type == 'text' else None
        if match:
            item.attrSet('class', 'task')
            block.children[0].content = block.children[0].content[match.end():]
            block.children.insert(0, Token('task', 'input', 0, meta={'checked': match.group(1) != ' '}))


def render_task(renderer, tokens, index, options, env):
    return f'<input type="checkbox" disabled{" checked" if tokens[index].meta["checked"] else ""}> '


def render_image(renderer, tokens, index, options, env):
    """A link, because loading an external image would reveal who opens the card."""
    address = tokens[index].attrs['src']
    return f'<a href="{escape(address)}">{escape(tokens[index].content or address)}</a>'


parser = MarkdownIt('commonmark', {'html': False, 'breaks': True}).enable(['table', 'strikethrough'])
parser.core.ruler.push('links', add_links)
parser.core.ruler.push('tasks', add_tasks)
parser.add_render_rule('task', render_task)
parser.add_render_rule('image', render_image)


def render_markdown(text):
    """Safe HTML: raw HTML is escaped by the parser and the result is limited to the allowed tags."""
    html = nh3.clean(
        parser.render(text or ''), tags=ALLOWED_TAGS, attributes={
            'a': {'href', 'title'}, 'li': {'class'}, 'input': {'type', 'checked', 'disabled'}},
        url_schemes={'http', 'https', 'mailto'}, link_rel='noopener noreferrer nofollow',
        set_tag_attribute_values={'a': {'target': '_blank'}},
    )
    return mark_safe(html)
