"""Positions of the charts, which the templates draw as SVG. Numbers are text with a decimal point, for any language."""

import math

WIDTH, HEIGHT = 640, 240
LEFT, RIGHT, TOP, BOTTOM = 40, 12, 12, 28


def get_scale(highest):
    """A maximum and a step with round numbers, for about four lines."""
    step = max(1, math.ceil(highest / 4))
    magnitude = 10 ** (len(str(step)) - 1)
    step = next(value * magnitude for value in (1, 2, 5, 10) if value * magnitude >= step)
    return step * max(1, math.ceil(highest / step)), step


def number(value):
    return f'{value:.1f}'


def get_base(highest):
    maximum, step = get_scale(highest)

    def get_y(value):
        return TOP + (HEIGHT - TOP - BOTTOM) * (1 - value / maximum)
    return get_y, {
        'width': WIDTH, 'height': HEIGHT, 'left': LEFT, 'right': WIDTH - RIGHT, 'bottom': HEIGHT - BOTTOM,
        'grid': [{'value': value, 'y': number(get_y(value))} for value in range(0, maximum + 1, step)]}


def build_burndown(days):
    highest = max([day['remaining'] or 0 for day in days] + [day['ideal'] for day in days])
    get_y, chart = get_base(highest)
    spacing = (WIDTH - LEFT - RIGHT) / max(len(days) - 1, 1)
    for index, day in enumerate(days):
        day['x'] = number(LEFT + index * spacing)
        day['hover_x'] = number(LEFT + (index - .5) * spacing)
        if day['remaining'] is not None:
            day['y'] = number(get_y(day['remaining']))
    known = [day for day in days if day['remaining'] is not None]
    return {
        **chart, 'days': days, 'hover_width': number(spacing), 'last': known[-1] if known else None,
        'labels': days[::max(1, math.ceil(len(days) / 6))],
        'line': ' '.join(f'{day["x"]},{day["y"]}' for day in known),
        'ideal': ' '.join(f'{day["x"]},{number(get_y(day["ideal"]))}' for day in days)}


def build_velocity(sprints):
    """Two bars for each sprint. In points, unless no sprint has them."""
    unit = 'points' if any(sprint.points_planned or sprint.points_completed for sprint in sprints) else 'cards'
    groups = [{
        'sprint': sprint, 'planned': getattr(sprint, f'{unit}_planned'),
        'completed': getattr(sprint, f'{unit}_completed')} for sprint in sprints]
    get_y, chart = get_base(max(max(group['planned'], group['completed']) for group in groups))
    spacing = (WIDTH - LEFT - RIGHT) / len(groups)
    bar = min(24, spacing / 3)
    for index, group in enumerate(groups):
        center = LEFT + (index + .5) * spacing
        group['center'] = number(center)
        group['hover_x'] = number(center - spacing / 2)
        group['bars'] = [{
            'kind': kind, 'value': group[kind], 'x': number(x), 'y': number(get_y(group[kind])),
            'height': number(HEIGHT - BOTTOM - get_y(group[kind])), 'label_x': number(x + bar / 2),
            'label_y': number(get_y(group[kind]) - 4),
        } for kind, x in (('planned', center - bar - 1), ('completed', center + 1))]
    average = sum(group['completed'] for group in groups) / len(groups)
    return {**chart, 'unit': unit, 'groups': groups, 'bar': number(bar), 'hover_width': number(spacing),
            'average': round(average, 1)}
