// assistant-art.js — спрайты Ключика и чистая отрисовка на canvas.
// Сгенерировано build_art.py. Каждый кадр ровно 16 на 16, '.' прозрачен.

export const PALETTE = Object.freeze({
  ".": null,
  "K": "#1b1b2f",
  "B": "#4f8cff",
  "L": "#a9c8ff",
  "W": "#ffffff",
  "Y": "#ffd166",
  "P": "#ffb3d1",
  "R": "#ef4444"
});

export const FRAMES = Object.freeze({
  idle: [
    [
      "................",
      "...KKKKKK.......",
      "..KBBBBBBK......",
      "..KWWBBWWK......",
      "..KWK..KWK......",
      "..KBB..BBK......",
      "..KPBBBBPK......",
      "..KBBKKBBK......",
      "...KKKKKK.......",
      "....KBBK........",
      "....KYBK........",
      "....KBBKBBK.....",
      "....KBBKBBK.....",
      "....KBLK........",
      "....KBBKBBK.....",
      "....KBBKBBK....."
    ],
    [
      "................",
      "....KKKKKK......",
      "...KBBBBBBK.....",
      "...KWWBBWWK.....",
      "...KWK..KWK.....",
      "...KBB..BBK.....",
      "...KPBBBBPK.....",
      "...KBBKKBBK.....",
      "....KKKKKK......",
      "....KBBK........",
      "....KYBK........",
      "....KBBKBBK.....",
      "....KBBKBBK.....",
      "....KBLK........",
      "....KBBKBBK.....",
      "....KBBKBBK....."
    ]
  ],
  blink: [
    [
      "................",
      "...KKKKKK.......",
      "..KBBBBBBK......",
      "..KBBBBBBK......",
      "..KKK..KKK......",
      "..KBB..BBK......",
      "..KPBBBBPK......",
      "..KBBKKBBK......",
      "...KKKKKK.......",
      "....KBBK........",
      "....KYBK........",
      "....KBBKBBK.....",
      "....KBBKBBK.....",
      "....KBLK........",
      "....KBBKBBK.....",
      "....KBBKBBK....."
    ]
  ],
  wave: [
    [
      "................",
      "....KKKKKK......",
      "...KBBBBBBK.....",
      "...KWWBBWWK.....",
      "...KWK..KWK.....",
      "...KBB..BBK.....",
      "...KPBBBBPK.....",
      "...KBBKKBBK.....",
      "....KKKKKK......",
      "....KBBK........",
      "....KYBK........",
      "....KBBKBBK.....",
      "....KBBKBBK.....",
      "....KBLK........",
      "....KBBKBBK.....",
      "....KBBKBBK....."
    ],
    [
      "................",
      ".....KKKKKK.....",
      "....KBBBBBBK....",
      "....KWWBBWWK....",
      "....KWK..KWK....",
      "....KBB..BBK....",
      "....KPBBBBPK....",
      "....KBBKKBBK....",
      ".....KKKKKK.....",
      "....KBBK........",
      "....KYBK........",
      "....KBBKBBK.....",
      "....KBBKBBK.....",
      "....KBLK........",
      "....KBBKBBK.....",
      "....KBBKBBK....."
    ]
  ],
  happy: [
    [
      "................",
      "...KKKKKK.......",
      ".YKBBBBBBK......",
      "..KBKBBBKK...Y..",
      "..KKB..KBK......",
      "..KBB..BBK......",
      "..KPBBBBPK......",
      "..KBKRRKBK......",
      "...KKKKKK.......",
      "....KBBK........",
      "....KYBK........",
      "....KBBKBBK.....",
      "....KBBKBBK.....",
      "....KBLK........",
      "....KBBKBBK.....",
      "....KBBKBBK....."
    ],
    [
      "................",
      "....KKKKKK......",
      "..YKBBBBBBK.....",
      "...KBKBBBKK...Y.",
      "...KKB..KBK.....",
      "...KBB..BBK.....",
      "...KPBBBBPK.....",
      "...KBKRRKBK.....",
      "....KKKKKK......",
      "....KBBK........",
      "....KYBK........",
      "....KBBKBBK.....",
      "....KBBKBBK.....",
      "....KBLK........",
      "....KBBKBBK.....",
      "....KBBKBBK....."
    ]
  ],
  talk: [
    [
      "................",
      "...KKKKKK.......",
      "..KBBBBBBK......",
      "..KWWBBWWK......",
      "..KWK..KWK......",
      "..KBB..BBK......",
      "..KPBBBBPK......",
      "..KBBKRBBK......",
      "...KKKKKK.......",
      "....KBBK........",
      "....KYBK........",
      "....KBBKBBK.....",
      "....KBBKBBK.....",
      "....KBLK........",
      "....KBBKBBK.....",
      "....KBBKBBK....."
    ],
    [
      "................",
      "...KKKKKK.......",
      "..KBBBBBBK......",
      "..KWWBBWWK......",
      "..KWK..KWK......",
      "..KBB..BBK......",
      "..KPBBBBPK......",
      "..KBBRKBBK......",
      "...KKKRKK.......",
      "....KBBK........",
      "....KYBK........",
      "....KBBKBBK.....",
      "....KBBKBBK.....",
      "....KBLK........",
      "....KBBKBBK.....",
      "....KBBKBBK....."
    ]
  ]
});

/**
 * Рисует кадр анимации в сетке 16 на 16.
 * @param {fillStyle: string, fillRect: Function} ctx контекст canvas 2d
 * @param {x?: number, y?: number, pixel?: number, frame?: string, step?: number, flip?: boolean} opts
 */
export function drawAssistant(ctx, { x = 0, y = 0, pixel = 4, frame = 'idle', step = 0, flip = false } = {}) {
  const list = FRAMES[frame] ?? FRAMES.idle;
  const sprite = list[((step % list.length) + list.length) % list.length];
  ctx.imageSmoothingEnabled = false;
  for (let row = 0; row < 16; row += 1) {
    for (let col = 0; col < 16; col += 1) {
      const color = PALETTE[sprite[row][flip ? 15 - col : col]];
      if (!color) continue;
      ctx.fillStyle = color;
      ctx.fillRect(x + col * pixel, y + row * pixel, pixel, pixel);
    }
  }
}

export const ASSISTANT_SIZE = 16;
export const ASSISTANT_NAME = 'Ключик';
