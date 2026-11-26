"""Генератор спрайтов Ключика. Запуск: python3 build_art.py

Строит все кадры в сетке 16 на 16 и проверяет размеры перед записью.
Ручной ввод строк спрайтов запрещен: ошибки в длине строки ловит этот скрипт.
Ключ читается по трем признакам: дужка с отверстием, длинный ствол, два зубчика.
"""

from pathlib import Path

W = H = 16
PALETTE = {
    '.': None,
    'K': '#1b1b2f',
    'B': '#4f8cff',
    'L': '#a9c8ff',
    'W': '#ffffff',
    'Y': '#ffd166',
    'P': '#ffb3d1',
    'R': '#ef4444',
}


def blank():
    return [['.'] * W for _ in range(H)]


def put(g, x, y, c):
    if 0 <= x < W and 0 <= y < H:
        g[y][x] = c


def rect(g, x0, y0, x1, y1, c):
    for y in range(y0, y1 + 1):
        for x in range(x0, x1 + 1):
            put(g, x, y, c)


def base():
    g = blank()
    # Дужка: скругленный контур, сильное кольцо и сквозное отверстие.
    rect(g, 3, 1, 8, 1, 'K')
    rect(g, 2, 2, 9, 7, 'K')
    rect(g, 3, 8, 8, 8, 'K')
    rect(g, 3, 2, 8, 7, 'B')
    rect(g, 5, 4, 6, 5, '.')
    # Глаза по бокам от отверстия.
    rect(g, 3, 3, 4, 4, 'W')
    rect(g, 7, 3, 8, 4, 'W')
    put(g, 4, 4, 'K')
    put(g, 7, 4, 'K')
    put(g, 3, 6, 'P')
    put(g, 8, 6, 'P')
    rect(g, 5, 7, 6, 7, 'K')
    # Ствол и два крупных зубчика.
    rect(g, 4, 9, 7, 15, 'K')
    rect(g, 5, 9, 6, 15, 'B')
    rect(g, 8, 11, 9, 12, 'B')
    rect(g, 10, 11, 10, 12, 'K')
    rect(g, 8, 14, 9, 15, 'B')
    rect(g, 10, 14, 10, 15, 'K')
    put(g, 5, 10, 'Y')
    put(g, 6, 13, 'L')
    return g


def clone(g):
    return [row[:] for row in g]


def shift_bow(g, dx):
    for y in range(0, 9):
        row = g[y][:]
        for x in range(W):
            src = x - dx
            g[y][x] = row[src] if 0 <= src < W else '.'
    return g


def closed_eyes(g):
    rect(g, 3, 3, 4, 4, 'B')
    rect(g, 7, 3, 8, 4, 'B')
    rect(g, 3, 4, 4, 4, 'K')
    rect(g, 7, 4, 8, 4, 'K')


def blink():
    g = base()
    closed_eyes(g)
    return g


def happy_eyes(g):
    rect(g, 3, 3, 4, 4, 'B')
    rect(g, 7, 3, 8, 4, 'B')
    put(g, 3, 4, 'K')
    put(g, 4, 3, 'K')
    put(g, 7, 4, 'K')
    put(g, 8, 3, 'K')


def happy0():
    g = base()
    happy_eyes(g)
    rect(g, 4, 7, 7, 7, 'K')
    rect(g, 5, 7, 6, 7, 'R')
    put(g, 1, 2, 'Y')
    put(g, 13, 3, 'Y')
    return g


def talk0():
    g = base()
    put(g, 5, 7, 'K')
    put(g, 6, 7, 'R')
    return g


def talk1():
    g = base()
    rect(g, 5, 7, 6, 7, 'K')
    put(g, 5, 7, 'R')
    put(g, 6, 8, 'R')
    return g


FRAMES = {
    'idle': [base(), shift_bow(clone(base()), 1)],
    'blink': [blink()],
    'wave': [shift_bow(clone(base()), 1), shift_bow(clone(base()), 2)],
    'happy': [happy0(), shift_bow(happy0(), 1)],
    'talk': [talk0(), talk1()],
}

for name, frames in FRAMES.items():
    for i, frame in enumerate(frames):
        assert len(frame) == 16, (name, i, 'строк')
        for row in frame:
            assert len(row) == 16, (name, i, ''.join(row), len(row))
            for ch in row:
                assert ch in PALETTE, (name, i, ch)


def js_array(frames):
    rows = []
    for frame in frames:
        body = ',\n'.join('      ' + repr(''.join(row)).replace("'", '"') for row in frame)
        rows.append('    [\n' + body + '\n    ]')
    return '[\n' + ',\n'.join(rows) + '\n  ]'


palette_js = ',\n'.join(f"  {repr(k).replace(chr(39), chr(34))}: {('null' if v is None else repr(v).replace(chr(39), chr(34)))}" for k, v in PALETTE.items())

source = f'''// assistant-art.js — спрайты Ключика и чистая отрисовка на canvas.
// Сгенерировано build_art.py. Каждый кадр ровно 16 на 16, '.' прозрачен.

export const PALETTE = Object.freeze({{
{palette_js}
}});

export const FRAMES = Object.freeze({{
  idle: {js_array(FRAMES['idle'])},
  blink: {js_array(FRAMES['blink'])},
  wave: {js_array(FRAMES['wave'])},
  happy: {js_array(FRAMES['happy'])},
  talk: {js_array(FRAMES['talk'])}
}});

/**
 * Рисует кадр анимации в сетке 16 на 16.
 * @param {{fillStyle: string, fillRect: Function}} ctx контекст canvas 2d
 * @param {{x?: number, y?: number, pixel?: number, frame?: string, step?: number, flip?: boolean}} opts
 */
export function drawAssistant(ctx, {{ x = 0, y = 0, pixel = 4, frame = 'idle', step = 0, flip = false }} = {{}}) {{
  const list = FRAMES[frame] ?? FRAMES.idle;
  const sprite = list[((step % list.length) + list.length) % list.length];
  ctx.imageSmoothingEnabled = false;
  for (let row = 0; row < 16; row += 1) {{
    for (let col = 0; col < 16; col += 1) {{
      const color = PALETTE[sprite[row][flip ? 15 - col : col]];
      if (!color) continue;
      ctx.fillStyle = color;
      ctx.fillRect(x + col * pixel, y + row * pixel, pixel, pixel);
    }}
  }}
}}

export const ASSISTANT_SIZE = 16;
export const ASSISTANT_NAME = 'Ключик';
'''

out = Path(__file__).with_name('assistant-art.js')
out.write_text(source, encoding='utf-8')
print(f'OK: {out}, кадров: {sum(len(f) for f in FRAMES.values())}')
