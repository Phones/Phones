#!/usr/bin/env python3
"""Converte a foto de perfil (qualquer .png, .jpg, .jpeg ou .webp em
referencias/) em arte de caracteres e salva em assets/avatar.json.
Só precisa rodar de novo se trocar a foto.

Dois estilos (ESTILO, logo abaixo):
- "braille": cada caractere braille (⠁⠃⠿⣿...) tem 8 pontos (2x4), cada ponto
  aceso ou apagado. Dá ~8x mais resolução que o ASCII, por isso fica nítido.
  Os tons de cinza viram densidade de pontos (dithering Floyd-Steinberg).
- "ascii": cada caractere é escolhido pelo brilho do pixel (rampa de 70
  níveis). Com COLORIDO = True, ele também é pintado com a cor do pixel.
Sem cor, a arte é invertida por tema (claro no escuro, escuro no claro).

No fim, regenera o card (assets/neofetch-*.svg) com o avatar novo e, se o
README.md ainda não mostrar o card, adiciona ele no topo. Ou seja: trocou a
foto, rodou este script, o README já está atualizado.

Requer Pillow:  pip install pillow
Uso:  python3 scripts/ascii_avatar.py              (usa a imagem em referencias/)
      python3 scripts/ascii_avatar.py minha-foto.jpg
"""
import json
import sys
from pathlib import Path

from PIL import Image, ImageEnhance, ImageFilter, ImageOps

ROOT = Path(__file__).resolve().parent.parent
EXTS = (".png", ".jpg", ".jpeg", ".webp")
OUT = ROOT / "assets" / "avatar.json"

ESTILO = "braille"          # "braille" (pontos, mais nítido) ou "ascii"
COLS = {"braille": 110, "ascii": 127}   # colunas de caracteres (mais = mais definição)
LARGURA = 419               # largura da arte no SVG (px); a altura sai da foto
DITHER = True               # braille: True = meios-tons com pontos; False = só preto/branco
MARGIN = 4                  # corta a borda da imagem (px)
COLORIDO = False            # ascii: True = cada caractere com a cor da foto
GAMMA = 1.0                 # < 1 deixa a arte mais "cheia"; > 1, mais vazada
COLORS = 40                 # tamanho da paleta (só no modo colorido)
CORNER = 0.09               # raio dos cantos arredondados (fração da largura)

RAMP = " .'`^\",:;Il!i><~+_-?][}{1)(|\\/tfjrxnuvczXYUJCLQ0OZmwqpdbkhao*#MW&8%B@$"


def find_source() -> Path:
    """Foto passada na linha de comando; senão, a imagem em referencias/
    (se houver várias, prefere uma chamada image.*; senão, a mais recente)."""
    if len(sys.argv) > 1:
        return Path(sys.argv[1])
    imgs = [p for p in (ROOT / "referencias").glob("*") if p.suffix.lower() in EXTS]
    if not imgs:
        sys.exit("nenhuma imagem (.png/.jpg/.jpeg/.webp) em referencias/ — "
                 "coloque uma lá ou passe o caminho: python3 scripts/ascii_avatar.py foto.jpg")
    named = [p for p in imgs if p.stem.lower() == "image"]
    return (named or sorted(imgs, key=lambda p: p.stat().st_mtime))[-1]


# bit de cada ponto dentro do caractere braille (coluna, linha) -> U+2800 + bits
BRAILLE_BITS = {(0, 0): 0x01, (0, 1): 0x02, (0, 2): 0x04, (0, 3): 0x40,
                (1, 0): 0x08, (1, 1): 0x10, (1, 2): 0x20, (1, 3): 0x80}


def braille(im: Image.Image, cols: int, cell: tuple) -> dict:
    """Cada caractere = bloco de 2x4 pontos. Ponto aceso onde a imagem (já
    invertida para o tema claro) é clara."""
    w, h = im.size
    dw, dh = cell[0] / 2, cell[1] / 4          # tamanho de um ponto no SVG
    W = cols * 2
    H = round(h / w * W * dw / dh / 4) * 4     # múltiplo de 4 (linhas inteiras)
    gray = ImageOps.equalize(im.resize((W, H), Image.LANCZOS).convert("L"))
    gray = gray.filter(ImageFilter.UnsharpMask(radius=1, percent=80, threshold=0))
    r = CORNER * W * dw                          # cantos arredondados, em px do SVG
    lines = {}
    for mode in ("dark", "light"):
        g = gray if mode == "dark" else ImageOps.invert(gray)
        g = g.point(lambda v: round(255 * (v / 255) ** GAMMA))
        bits = g.convert("1", dither=Image.Dither.FLOYDSTEINBERG if DITHER else Image.Dither.NONE)
        out = []
        for row in range(H // 4):
            chars = []
            for col in range(cols):
                code = 0
                for (dx, dy), bit in BRAILLE_BITS.items():
                    x, y = col * 2 + dx, row * 4 + dy
                    cx = min(x + 0.5, W - x - 0.5) * dw
                    cy = min(y + 0.5, H - y - 0.5) * dh
                    if cx < r and cy < r and (r - cx) ** 2 + (r - cy) ** 2 > r * r:
                        continue
                    if bits.getpixel((x, y)):
                        code |= bit
                # vazio = U+2800 (braille em branco), mesma largura dos outros
                chars.append(chr(0x2800 + code))
            out.append("".join(chars))
        lines[mode] = out
    return lines


def main() -> None:
    src = find_source()
    im = ImageOps.exif_transpose(Image.open(src))   # fotos de celular vêm giradas no EXIF
    if im.mode in ("RGBA", "LA", "P"):               # transparência vira fundo branco
        im = im.convert("RGBA")
        bg = Image.new("RGBA", im.size, (255, 255, 255, 255))
        im = Image.alpha_composite(bg, im)
    im = im.convert("RGB")
    w, h = im.size
    im = im.crop((MARGIN, MARGIN, w - MARGIN, h - MARGIN))
    im = im.filter(ImageFilter.UnsharpMask(radius=1.5, percent=120, threshold=2))
    im = ImageEnhance.Color(im).enhance(1.15)
    cols = COLS[ESTILO]
    cell = (LARGURA / cols, LARGURA / cols / 0.6)   # fonte monoespaçada: largura = 0,6 x altura
    if ESTILO == "braille":
        lines = braille(im, cols, cell)
        rows = len(lines["dark"])
        OUT.write_text(json.dumps({"cell": cell, "lines": lines}, ensure_ascii=False), encoding="utf-8")
        print(f"{src.name}: braille, {rows} linhas x {cols} colunas "
              f"({cols * 2}x{rows * 4} pontos) -> {OUT.relative_to(ROOT)}")
        atualizar_perfil()
        return
    COLS_, CELL = cols, cell
    w, h = im.size
    rows = round(h / w * COLS_ * CELL[0] / CELL[1])
    small = im.resize((COLS_, rows), Image.LANCZOS)
    gray = small.convert("L")
    # paleta por tema: no escuro as cores precisam de mais brilho (o caractere
    # cobre só parte da célula); no claro, um pouco mais de contraste
    themes = {}
    for mode, bright, sat in (("dark", 1.35, 1.25), ("light", 0.95, 1.2)) if COLORIDO else ():
        img = ImageEnhance.Color(ImageEnhance.Brightness(small).enhance(bright)).enhance(sat)
        pal = img.quantize(colors=COLORS, method=Image.Quantize.MEDIANCUT)
        p = pal.getpalette()[: COLORS * 3]
        themes[mode] = (pal, ["#%02x%02x%02x" % tuple(p[i * 3:i * 3 + 3]) for i in range(COLORS)])

    if not COLORIDO:
        gray = ImageOps.equalize(gray)  # espalha os tons: separa melhor pele, cabelo e fundo
    lo, hi = min(gray.getdata()), max(gray.getdata())
    r = CORNER * COLS_
    lines = {"dark": [], "light": []}
    runs = {"dark": [], "light": []}
    for y in range(rows):
        chars = {"dark": [], "light": []}
        row_runs = {"dark": [], "light": []}
        for x in range(COLS_):
            # cantos arredondados (corrige a proporção do caractere)
            cx = min(x + 0.5, COLS_ - x - 0.5)
            cy = min(y + 0.5, rows - y - 0.5) * CELL[1] / CELL[0]
            if cx < r and cy < r and (r - cx) ** 2 + (r - cy) ** 2 > r * r:
                for m in chars:
                    chars[m].append(" ")
                continue
            lum = (gray.getpixel((x, y)) - lo) / max(1, hi - lo)
            if COLORIDO:
                # sempre há um caractere (a cor carrega a imagem); brilho = densidade
                d = {m: 0.25 + 0.75 * lum ** 0.7 for m in chars}
            else:
                # uma cor só: a densidade do caractere carrega a imagem. No tema
                # escuro o caractere é claro (claro = denso); no claro, o inverso
                d = {"dark": lum ** GAMMA, "light": (1 - lum) ** GAMMA}
            for m in chars:
                chars[m].append(RAMP[round(d[m] * (len(RAMP) - 1))])
            if not COLORIDO:
                continue
            for mode, (pal, hexes) in themes.items():
                c, rr = hexes[pal.getpixel((x, y))], row_runs[mode]
                if rr and rr[-1][2] == c and rr[-1][1] == x:
                    rr[-1][1] = x + 1
                else:
                    rr.append([x, x + 1, c])
        for m in lines:
            lines[m].append("".join(chars[m]).rstrip())
            runs[m].append(row_runs[m])
    out = {"cell": CELL, "lines": lines}
    if COLORIDO:
        out["runs"] = runs
    OUT.write_text(json.dumps(out), encoding="utf-8")
    modo = f"{sum(len(r) for r in runs['dark'])} trechos de cor" if COLORIDO else "sem cor"
    print(f"{src.name}: ascii, {rows} linhas x {COLS_} colunas, {modo} -> {OUT.relative_to(ROOT)}")
    atualizar_perfil()


README = ROOT / "README.md"
BLOCO_README = """<a href="https://github.com/{user}">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/neofetch-dark.svg">
    <img alt="{tag}: avatar em arte de caracteres ao lado de informações estilo neofetch e estatísticas do GitHub" src="assets/neofetch-light.svg" width="100%">
  </picture>
</a>
"""


def atualizar_perfil() -> None:
    """Regenera o card neofetch com o avatar novo (usando os dados salvos em
    assets/cache.json, sem internet) e garante que o README mostra o card."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import build
    from datetime import datetime, timezone

    if build.CACHE.exists() and "data" in json.loads(build.CACHE.read_text(encoding="utf-8")):
        d = build.from_json(json.loads(build.CACHE.read_text(encoding="utf-8"))["data"])
        now = datetime.now(timezone.utc)
        for mode, t in build.THEMES.items():
            (build.ASSETS / f"neofetch-{mode}.svg").write_text(build.neofetch_svg(d, t, now), encoding="utf-8")
        print("card atualizado: assets/neofetch-dark.svg e assets/neofetch-light.svg")
    else:
        print("sem assets/cache.json ainda: rode python3 scripts/build.py para gerar o card")

    texto = README.read_text(encoding="utf-8") if README.exists() else ""
    if "assets/neofetch-" in texto:
        print("README.md já mostra o card (nada a mudar)")
        return
    bloco = BLOCO_README.format(user=build.USER, tag=build.TAG)
    README.write_text(bloco + ("\n<br>\n\n" + texto if texto.strip() else ""), encoding="utf-8")
    print("README.md: card com o avatar adicionado no topo")


if __name__ == "__main__":
    main()
