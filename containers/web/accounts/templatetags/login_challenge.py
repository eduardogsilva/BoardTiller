from django import template

from accounts import challenge

register = template.Library()


@register.simple_tag
def login_challenge_disabled():
    return challenge.challenge_is_disabled()
