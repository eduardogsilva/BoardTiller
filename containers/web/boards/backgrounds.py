"""Backgrounds included in the application. The art is drawn as SVG from a seed, so the same number always results in
the same image and nothing is stored."""

import math
from random import Random

WIDTH, HEIGHT = 1600, 900
MAX_SEED = 999_999
PALETTES = [
    ('#0f2027', '#1f5f6b', '#2c9c91', '#8fd9b6', '#f4f1bb'),
    ('#2b1055', '#5f2c82', '#a044a0', '#f06292', '#ffc3a0'),
    ('#03254c', '#1167b1', '#187bcd', '#4fb3e8', '#d0efff'),
    ('#1b4332', '#2d6a4f', '#52b788', '#95d5b2', '#e9f5db'),
    ('#3d1e6d', '#8c2f7b', '#e0475b', '#ff8c42', '#ffd166'),
    ('#22223b', '#4a4e69', '#7d7599', '#c9ada7', '#f2e9e4'),
    ('#5f0f40', '#9a031e', '#e36414', '#fb8b24', '#ffe3b3'),
    ('#10002b', '#3c096c', '#7b2cbf', '#c77dff', '#e0c3fc'),
    ('#073b4c', '#118ab2', '#06d6a0', '#ffd166', '#ef798a'),
    ('#1d3557', '#457b9d', '#a8dadc', '#f1faee', '#e63946'),
]


def mix(first, second, amount):
    channels = [
        round(int(first[start:start + 2], 16) * (1 - amount) + int(second[start:start + 2], 16) * amount)
        for start in (1, 3, 5)]
    return '#{:02x}{:02x}{:02x}'.format(*channels)


def pick_color(palette, amount):
    """The color at a point, from 0 to 1, of the gradient formed by the palette."""
    position = min(max(amount, 0), 1) * (len(palette) - 1)
    index = min(int(position), len(palette) - 2)
    return mix(palette[index], palette[index + 1], position - index)


def draw_waves(random, palette):
    shapes = [f'<rect width="{WIDTH}" height="{HEIGHT}" fill="{palette[-1]}"/>']
    layers = 7
    for layer in range(layers):
        base = HEIGHT * (0.12 + 0.13 * layer)
        waves = [(random.uniform(15, 60), random.uniform(0.6, 2.2), random.uniform(0, math.tau)) for part in range(2)]
        points = ' '.join(
            f'{x},{base + sum(size * math.sin(math.tau * rate * x / WIDTH + start) for size, rate, start in waves):.0f}'
            for x in range(0, WIDTH + 1, 20))
        color = pick_color(palette, 0.9 - layer / (layers - 1) * 0.9)
        shapes.append(f'<polygon points="0,{HEIGHT} {points} {WIDTH},{HEIGHT}" fill="{color}"/>')
    return shapes


def draw_triangles(random, palette):
    columns, rows = 14, 8
    width, height = WIDTH / columns, HEIGHT / rows
    angle = random.uniform(0, math.tau)
    # The grid goes beyond the image, so its edges are never visible.
    grid = [
        [((column + random.uniform(-0.38, 0.38)) * width, (row + random.uniform(-0.38, 0.38)) * height)
         for column in range(-1, columns + 2)] for row in range(-1, rows + 2)]
    shapes = []
    for upper, lower in zip(grid, grid[1:]):
        for index in range(len(upper) - 1):
            corners = upper[index], upper[index + 1], lower[index + 1], lower[index]
            halves = (0, 1, 2), (0, 2, 3)
            if random.random() < 0.5:
                halves = (0, 1, 3), (1, 2, 3)
            for half in halves:
                points = [corners[corner] for corner in half]
                x = sum(point[0] for point in points) / 3 / WIDTH - 0.5
                y = sum(point[1] for point in points) / 3 / HEIGHT - 0.5
                amount = 0.5 + (x * math.cos(angle) + y * math.sin(angle)) * 0.85 + random.uniform(-0.07, 0.07)
                color = pick_color(palette, amount)
                path = ' '.join(f'{x:.0f},{y:.0f}' for x, y in points)
                shapes.append(f'<polygon points="{path}" fill="{color}" stroke="{color}"/>')
    return shapes


def draw_bubbles(random, palette):
    shapes = [f'<rect width="{WIDTH}" height="{HEIGHT}" fill="{palette[0]}"/>']
    for size in sorted((random.uniform(30, 330) for bubble in range(34)), reverse=True):
        color = pick_color(palette, random.uniform(0.15, 1))
        shapes.append(
            f'<circle cx="{random.uniform(0, WIDTH):.0f}" cy="{random.uniform(0, HEIGHT):.0f}" r="{size:.0f}"'
            f' fill="{color}" fill-opacity="{random.uniform(0.15, 0.45):.2f}"/>')
    return shapes


def draw_glow(random, palette):
    lights, shapes = [], []
    for index in range(7):
        color = palette[1 + index % (len(palette) - 1)]
        lights.append(
            f'<radialGradient id="light{index}"><stop stop-color="{color}" stop-opacity=".9"/>'
            f'<stop offset="1" stop-color="{color}" stop-opacity="0"/></radialGradient>')
        shapes.append(
            f'<circle cx="{random.uniform(0, WIDTH):.0f}" cy="{random.uniform(0, HEIGHT):.0f}"'
            f' r="{random.uniform(450, 850):.0f}" fill="url(#light{index})"/>')
    return [
        f'<defs>{"".join(lights)}</defs><rect width="{WIDTH}" height="{HEIGHT}" fill="{palette[0]}"/>', *shapes]


ART_STYLES = {'waves': draw_waves, 'triangles': draw_triangles, 'bubbles': draw_bubbles, 'glow': draw_glow}


def draw(style, seed):
    random = Random(seed)
    palette = PALETTES[int(random.random() * len(PALETTES))]
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="{HEIGHT}" viewBox="0 0 {WIDTH} {HEIGHT}">'
        f'{"".join(ART_STYLES[style](random, palette))}</svg>')
