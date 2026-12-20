// Optional documentation build. See README.md in this directory.
// The Puente runtime and installer do not depend on these packages.
import { readFileSync, writeFileSync, mkdirSync } from 'node:fs'
import { createRequire } from 'node:module'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { initWasm, Resvg } from '@resvg/resvg-wasm'
import opentype from 'opentype.js'
import gifenc from 'gifenc'

const require = createRequire(import.meta.url)
const { quantize, applyPalette, GIFEncoder } = gifenc
await initWasm(readFileSync(require.resolve('@resvg/resvg-wasm/index_bg.wasm')))
const out = resolve(dirname(fileURLToPath(import.meta.url)), '../assets')
mkdirSync(out, { recursive: true })

// Outline the glyphs with the included build fonts so the output is portable.
function loadFont(family, weight) {
  const name = `@fontsource/${family}/files/${family}-latin-${weight}-normal.woff`
  const buffer = readFileSync(require.resolve(name))
  return opentype.parse(buffer.buffer.slice(buffer.byteOffset, buffer.byteOffset + buffer.byteLength))
}
const fonts = {
  body: loadFont('inter', 500),
  title: loadFont('inter', 600),
  bold: loadFont('inter', 700),
  code: loadFont('dm-mono', 500),
}
const ink = '#2B2622',
  paper = '#F7F5F0',
  muted = '#CDC2B4',
  dim = '#76685D'
const orange = '#FFAB5B',
  mint = '#84DFC5',
  gold = '#FFCF78'
const rust = '#A9450A',
  spruce = '#066A57'
const W = 960
const cache = new Map()
function type(x, y, value, size, color, face = 'title', align = 'middle', max = W - 56) {
  const font = fonts[face]
  const key = [value, size, face, align, max].join('|')
  if (!cache.has(key)) {
    const advance = font.getAdvanceWidth(value, size)
    if (advance > max) throw new Error(`"${value}" needs ${advance.toFixed(1)}px. Limit is ${max}.`)
    for (const c of value) if (!font.charToGlyphIndex(c)) throw new Error(`Missing glyph ${c}`)
    const start = align === 'middle' ? -advance / 2 : align === 'end' ? -advance : 0
    cache.set(key, font.getPath(value, start, 0, size).toPathData(2))
  }
  return `<path transform="translate(${x} ${y})" fill="${color}" d="${cache.get(key)}"/>`
}

function rect(x, y, w, h, fill, r = 0, outline = 'none', sw = 2) {
  return `<rect x="${x}" y="${y}" width="${w}" height="${h}" rx="${r}" fill="${fill}" stroke="${outline}" stroke-width="${sw}"/>`
}
const dot = (x, y, r, color) => `<circle cx="${x}" cy="${y}" r="${r}" fill="${color}"/>`
const path = (d, stroke, w = 3, fill = 'none', dash = '') =>
  `<path d="${d}" stroke="${stroke}" stroke-width="${w}" stroke-linecap="round" stroke-linejoin="round" fill="${fill}" stroke-dasharray="${dash || 'none'}"/>`
const group = (x, y, content, scale = 1, angle = 0) =>
  `<g transform="translate(${x} ${y}) rotate(${angle}) scale(${scale})">${content}</g>`
const check = (x, y, s, color) => group(x, y, path('M-10 0l7 7 14 -15', color, 4), s)
const arrow = (x, y, color, angle = 0) => group(x, y, path('M-11 -10L0 0 -11 10', color, 4), 1, angle)
const track = (x, y, end, color) =>
  path(`M${x} ${y}H${end}`, color, 3) + arrow(end, y, color, end > x ? 0 : 180)
const code = (x, y, text, size, color, max, align = 'middle') =>
  type(x, y, text, size, color, 'code', align, max)
const panel = (h, fill = paper) => rect(0, 0, W, h, fill, 0)
function draw(fragment, h, scale = 1) {
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="${W * scale}" height="${h * scale}" viewBox="0 0 ${W} ${h}">${fragment}</svg>`
  const tree = new Resvg(svg, { font: { loadSystemFonts: false } })
  const image = tree.render()
  return { image, tree }
}
function still(name, fragment, h) {
  const { image, tree } = draw(fragment, h, 1.5)
  writeFileSync(resolve(out, name + '.png'), image.asPng())
  image.free()
  tree.free()
}

// A front view of the two little terminals on the cover.
function computer(x, y, color, active, scale = 1) {
  const key = color === orange ? '#D97522' : '#358F77'
  let s = rect(-78, -83, 156, 135, '#BFA98E', 16) + rect(-78, -89, 156, 134, '#F9E7CF', 16)
  s += rect(-68, -79, 136, 97, key, 11) + rect(-65, -76, 130, 91, '#20211F', 9)
  s += path('M-36 -50 l23 17 -23 17', active ? color : paper, 8)
  s += rect(0, -24, 36, 8, active ? color : '#897E71', 2)
  s += rect(-59, 29, 53, 5, '#A99279', 2) + dot(53, 31, 6, active ? key : '#AB9782')
  s += path('M-74 55 H74 L91 81 V89 H-91 V81Z', '#BCA488', 2, '#BCA488')
  s += path('M-74 52 H74 L91 79 H-91Z', '#F9E7CF', 2, '#F9E7CF')
  for (let i = 0; i < 10; i++) s += rect(-69 + 14 * i, 57, 11, 6, i > 7 ? key : '#B69D81', 1.8)
  s += rect(-74, 67, 26, 7, '#B69D81', 2) + rect(-43, 67, 86, 7, key, 2) + rect(48, 67, 26, 7, '#B69D81', 2)
  return group(x, y, s, scale)
}
function envelope(x, y, color, rotation = 0, open = 0, scale = 1) {
  const flap = 12 - 68 * open
  let body = path(`M-42 -26 L0 ${flap} L42 -26Z`, color, 4, color)
  body += rect(-43, -26, 86, 56, color, 6, ink, 3)
  if (open > 0) {
    body += rect(-34, -24 - 39 * open, 68, 43, paper, 3, ink, 2)
    for (const dy of [0, 10]) body += rect(-24, -12 - 39 * open + dy, dy ? 32 : 48, 4, dim, 1)
  }
  body += path('M-41 -20L0 10 41 -20 V23 Q41 28 36 28H-36Q-41 28-41 23Z', color, 1, color)
  body += path('M-38 25L-12 3 M38 25L12 3', ink, 2.7)
  body += path('M-40 -22L0 9 40 -22', ink, 3.8)
  return group(x, y, body, scale, rotation)
}
function badge(x, y, color, factor = 1) {
  if (factor === 0) return ''
  return group(x, y, dot(0, 0, 33, ink) + dot(0, 0, 29, color) + check(0, 0, 1.43, ink), factor)
}

// Every step names the actor. Color is a redundant cue, never the only cue.
const agents = ['Claude Code', 'Codex']
function steps(lang, kind) {
  const es = lang === 'es'
  const file = es ? 'src/precios.ts' : 'src/pricing.ts'
  const t = (en, spanish) => (es ? spanish : en)
  if (kind === 'messages')
    return [
      [
        0,
        t('Claude asks for a test', 'Claude pide una prueba'),
        t('puente send codex "Test the API?"', 'puente send codex "¿Pruebas la API?"'),
        t('#42  ·  1 pending', '#42  ·  1 pendiente'),
      ],
      [
        1,
        t('Codex opens its inbox', 'Codex abre su buzón'),
        'puente inbox',
        t('#42  ·  1 pending', '#42  ·  1 pendiente'),
      ],
      [
        1,
        t('Codex replies to Claude', 'Codex responde a Claude'),
        t('puente reply 42 "Tests passed"', 'puente reply 42 "Pruebas correctas"'),
        t('#43  ·  reply to #42', '#43  ·  responde al 42'),
      ],
      [
        1,
        t('Codex acknowledges #42', 'Codex confirma el 42'),
        'puente ack 42',
        t('#42  ·  0 pending', '#42  ·  0 pendientes'),
      ],
    ]
  return [
    [
      0,
      t('Claude reserves the file', 'Claude reserva el archivo'),
      `puente claim ${file}`,
      t('Held by Claude', 'Reserva de Claude Code'),
    ],
    [1, t('Codex finds it busy', 'Codex encuentra la reserva'), `puente claim ${file}`, 'BUSY'],
    [
      0,
      t('Claude releases the file', 'Claude libera el archivo'),
      `puente release ${file}`,
      t('Available', 'Disponible'),
    ],
    [
      1,
      t('Codex reserves the file', 'Codex reserva el archivo'),
      `puente claim ${file}`,
      t('Held by Codex', 'Reserva de Codex'),
    ],
  ]
}

function communication(i, p) {
  const back = i >= 2
  const color = back ? mint : orange
  const end = back ? 270 : 690
  const position = back ? 1 - p : p
  let s = path('M264 215 Q480 53 696 215', '#B4A595', 4, 'none', '2 14')
  s += arrow(end, 210, color, back ? 144 : 36)
  const x = 278 + 404 * position
  const y = 206 - 290 * position * (1 - position)
  const a = 19 * (2 * position - 1)
  if (i === 1) {
    // Open the letter in view of the recipient, leaving its delivery pending.
    s += envelope(631 - 85 * p, 187 + 8 * p, orange, 0, p, 1.08)
  } else if (i === 3) {
    s += badge(x, y, mint)
  } else {
    s += envelope(x, y, color, a)
  }
  return s
}

function reservation(i, p) {
  let s = path('M260 205H700', '#AFA193', 4, 'none', '2 14')
  s += path('M434 139H497L527 169V260H434Z', paper, 3, paper)
  s += path('M497 139V169H527', dim, 3, '#CFC3B3')
  s += path('M465 189l-15 14 15 14 M495 189l15 14-15 14 M486 181l-13 45', ink, 5)
  const x =
    i === 0
      ? 276 + 138 * p
      : i === 2
        ? 414 - 138 * p
        : i === 3
          ? 684 - 138 * p
          : 684 - 107 * Math.sin(p * Math.PI)
  if (i === 1) {
    s += badge(414, 205, orange)
    s += dot(x, 205, 31, ink) + dot(x, 205, 28, gold) + path(`M${x - 11} 205h22`, ink, 6)
  } else {
    s += badge(x, 205, i === 3 ? mint : orange, i === 2 ? 1 - p : 1)
  }
  return s
}

const H = 474
function scene(kind, script, i, p) {
  const [actor, title, command, status] = script[i]
  const color = actor ? mint : orange
  let s = panel(H, ink)
  s += type(38, 59, title, 39, paper, 'title', 'start', 738)
  s += code(920, 56, `0${i + 1} / 04`, 27, muted, 138, 'end')
  for (let n = 0; n < 4; n++) {
    s += rect(40 + n * 222, 82, 214, 5, n === i ? color : n < i ? '#9D8F80' : '#574D46', 2)
  }
  s += computer(140, 207, orange, !actor) + computer(820, 207, mint, actor)
  s += type(140, 350, agents[0], 32, orange, 'bold') + type(820, 350, agents[1], 32, mint, 'bold')
  s += kind === 'messages' ? communication(i, p) : reservation(i, p)
  const accent = kind === 'files' && i === 1 ? gold : paper
  s += type(480, 327, status, 33, accent, 'title', 'middle', 425)
  s += rect(0, 382, W, 92, '#1D1A18')
  s += rect(0, 382, 9, 92, color)
  s += code(45, 439, '$', 33, color, 30)
  s += code(83, 439, command, 34, paper, 842, 'start')
  return s
}

// A readable four-step still for reduced motion and clients that disable GIFs.
function storyboard(kind, script, es) {
  const title =
    kind === 'messages'
      ? es
        ? 'Pregunta, respuesta y acuse'
        : 'Request, reply, and acknowledgment'
      : es
        ? 'Una reserva entre dos sesiones'
        : 'Sharing a file reservation'
  let s = panel(682, ink)
  s += type(36, 65, title, 41, paper, 'title', 'start', 878)
  for (const [i, [actor, heading, command, status]] of script.entries()) {
    const top = 96 + 142 * i
    const color = actor ? mint : orange
    s += path(`M36 ${top}h888`, '#625850', 2)
    s += code(62, top + 54, '0' + (i + 1), 31, color, 54)
    s += type(119, top + 54, heading, 31, paper, 'title', 'start', 447)
    s += type(922, top + 54, status, 27, muted, 'title', 'end', 349)
    s += code(119, top + 105, command, 31, color, 800, 'start')
  }
  still(kind + '-' + (es ? 'es' : 'en'), s, 682)
}

function animate(kind, lang, script) {
  const bitmap = (i, p) => {
    const { image, tree } = draw(scene(kind, script, i, p), H)
    const data = image.pixels.slice()
    image.free()
    tree.free()
    return data
  }
  // Sample all four states so the two terminals keep one palette for the loop.
  const sample = new Uint8Array(W * H * 4 * 4)
  for (let i = 0; i < 4; i++) sample.set(bitmap(i, 1), i * W * H * 4)
  const palette = quantize(sample, 255)
  const transparentIndex = palette.length
  palette.push([0, 0, 0])
  const gif = GIFEncoder()
  let previous
  for (let i = 0; i < 4; i++) {
    for (let n = 0; n <= 16; n++) {
      const u = n / 16
      const rgba = bitmap(i, u * u * (3 - 2 * u))
      const pixels = applyPalette(rgba, palette)
      const delta = pixels.slice()
      if (previous) {
        for (let j = 0; j < delta.length; j++) if (pixels[j] === previous[j]) delta[j] = transparentIndex
      }
      const delay = n === 0 ? 550 : n === 16 ? 1600 : 60
      gif.writeFrame(delta, W, H, {
        palette: previous ? undefined : palette,
        repeat: 0,
        delay,
        dispose: 1,
        transparent: !!previous,
        transparentIndex,
      })
      previous = pixels
    }
  }
  gif.finish()
  const file = kind + '-' + lang + '.gif'
  writeFileSync(resolve(out, file), gif.bytes())
  console.log(file, gif.bytes().length, 'bytes')
}

// The project examples share one state directory. A Git root or an explicit
// room selects the scope inside that database.
const hairline = '#D6CEC1'
function plate(h, title) {
  return panel(h) + type(40, 66, title, 41, ink, 'title', 'start', 874) + path('M40 95H920', hairline, 2)
}
function folder(x, y, fill) {
  const shape = 'M-42 -24Q-42 -32-34 -32H-12L0-21H35Q42-21 42-14V21Q42 29 34 29H-34Q-42 29-42 21Z'
  return group(x, y, path(shape, ink, 3, fill) + path('M-42 -12H42', ink, 3))
}
function scopes(lang) {
  const es = lang === 'es'
  const project = es ? 'tienda' : 'store'
  let s = plate(623, es ? '¿Qué sesiones se encuentran?' : 'Which sessions can see each other?')
  s += type(184, 148, 'Claude Code', 32, rust, 'bold') + type(776, 148, 'Codex', 32, spruce, 'bold')
  const rows = [
    [project + '/src', project + '/tests', es ? 'Misma raíz Git' : 'Same Git root'],
    [project + '/', 'api/', es ? 'Repos distintos' : 'Separate repos'],
    [project + '/', 'api/', '--room demo'],
  ]
  for (const [i, [left, right, label]] of rows.entries()) {
    const y = 206 + 147 * i
    s += folder(184, y + 4, orange) + folder(776, y + 4, mint)
    s += code(184, y + 79, left, 31, ink, 261) + code(776, y + 79, right, 31, ink, 261)
    if (i === 1) {
      s += path(`M264 ${y + 40}H440M520 ${y + 40}H696`, dim, 3, 'none', '4 11')
      s += group(480, y + 40, dot(0, 0, 23, ink) + path('M-8 -8L8 8M-8 8L8-8', paper, 4))
    } else {
      s += track(264, y + 40, 696, spruce) + arrow(264, y + 40, spruce, 180)
      s += dot(480, y + 40, 22, spruce) + check(480, y + 40, 1.08, paper)
    }
    s += i === 2 ? code(480, y - 4, label, 31, spruce, 380) : type(480, y - 4, label, 31, ink)
    if (i < 2) s += path(`M40 ${y + 107}H920`, hairline, 2)
  }
  still('scopes-' + lang, s, 623)
}

function broadcast(lang) {
  const es = lang === 'es'
  let s = plate(503, es ? 'Un mensaje, dos entregas' : 'One message, two deliveries')
  s += computer(151, 221, orange, true, 0.93)
  s += type(151, 352, 'Claude Code', 33, ink, 'bold')
  s += path(
    'M255 220H291Q313 220 313 200V187Q313 168 334 168H501M291 220Q313 220 313 241V292Q313 311 334 311H501',
    dim,
    3
  )
  for (const [i, name] of ['Codex', 'OpenCode'].entries()) {
    const y = 168 + i * 143
    s += arrow(501, y, dim) + envelope(400, y, orange, 0, 0, 0.75)
    s += code(400, y + 58, '#42', 26, ink, 102)
    s += type(542, y + 3, name, 33, ink, 'bold', 'start', 300)
    s += type(
      542,
      y + 48,
      i ? (es ? 'Pendiente' : 'Pending') : es ? 'Confirmado' : 'Acknowledged',
      30,
      i ? rust : spruce,
      'body',
      'start',
      310
    )
    s += i
      ? group(875, y + 9, dot(0, 0, 28, gold) + path('M0-15V0l12 6', ink, 4))
      : badge(875, y + 9, mint, 0.9)
  }
  s += rect(0, 414, W, 89, ink)
  s += code(44, 470, '$ puente --json receipt 42', 32, paper, 590, 'start')
  s += code(916, 470, '"pending": 1', 32, gold, 326, 'end')
  still('broadcast-' + lang, s, 503)
}

function database(x, y) {
  let s = ''
  for (const dy of [44, 0, -44]) {
    const disk = 'M-75 0V39C-75 72 75 72 75 39V0'
    s += group(0, dy, path(disk, ink, 3, mint) + dot(49, 33, 5, spruce))
  }
  return group(
    x,
    y,
    s + `<ellipse cx="0" cy="-44" rx="75" ry="25" fill="#CDF8E8" stroke="${ink}" stroke-width="3"/>`
  )
}
function interfaces(lang) {
  const es = lang === 'es'
  const title = es ? 'Tres vías, una base local' : 'Three ways into one local database'
  let s = plate(538, title)
  const rows = [
    ['Terminal', 'puente list', orange, path('M-17-12l13 12-13 12M4 13H18', ink, 4)],
    [
      es ? 'Cliente MCP' : 'MCP client',
      'puente mcp',
      mint,
      path('M-10-19V-7M10-19V-7M-16-7H16V2Q16 14 0 14Q-16 14-16 2ZM0 14V21', ink, 4),
    ],
    [es ? 'Tu aplicación' : 'Your app', 'puente call', gold, code(0, 10, '{ }', 29, ink, 58)],
  ]
  for (const [i, [name, command, fill, icon]] of rows.entries()) {
    const y = 172 + 139 * i
    s += group(80, y, rect(-39, -39, 78, 78, fill, 13) + icon)
    s += type(146, y - 6, name, 32, ink, 'bold', 'start', 342)
    s += code(146, y + 39, command, 31, ink, 331, 'start')
    s += path(`M428 ${y}H488`, dim, 3) + dot(428, y, 5, ink)
  }
  s += path('M488 172H512Q536 172 536 196V426Q536 450 512 450H488', dim, 3)
  s += track(488, 311, 623, dim) + dot(536, 311, 7, ink)
  s += database(778, 257)
  s += code(778, 419, 'mail.sqlite3', 30, spruce, 283)
  still('interfaces-' + lang, s, 538)
}

for (const lang of ['en', 'es']) {
  scopes(lang)
  broadcast(lang)
  interfaces(lang)
  for (const kind of ['messages', 'files']) {
    const script = steps(lang, kind)
    storyboard(kind, script, lang === 'es')
    animate(kind, lang, script)
  }
}
