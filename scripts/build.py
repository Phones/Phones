#!/usr/bin/env python3
"""Gera todos os SVGs do perfil (versões clara e escura) em assets/:

  neofetch-*.svg  cartão estilo neofetch: avatar em braille + infos + GitHub stats
  stats-*.svg     números grandes + heatmap de contribuições
  ghstats-*.svg   commits/PRs/issues/reviews, rank e contribuições por mês
  langs-*.svg     barra de linguagens

Só usa a biblioteca padrão e dados públicos do GitHub (API REST + página
pública de contribuições). No GitHub Actions o GITHUB_TOKEN aumenta o limite
de requisições. Rode com:  python3 scripts/build.py
"""
from __future__ import annotations

import json
import math
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from xml.sax.saxutils import escape

# ─────────────────────────────── EDITE AQUI ───────────────────────────────
USER = "Phones"
TAG = "phones@github"
# Uptime = sua idade, contada desde o nascimento (igual ao perfil do Andrew6rant).
# Formato: date(ano, mês, dia). Com None, mostra o tempo de conta no GitHub.
NASCIMENTO = date(1999, 7, 17)
# None = preenchido automaticamente. Linha None = linha em branco.
INFO = [
    ("OS", "Linux"),
    ("Uptime", None),                          # idade (NASCIMENTO) ou tempo de GitHub
    ("Host", "Engenharia de Computação"),
    ("Kernel", "Desenvolvedor Python"),
    ("IDE", "LunarVim, VS Code"),
    None,
    ("Linguagens.Programação", "Python, C++"),  # None = top linguagens dos seus repos
    None,
    ("Hobbies.Software", "Ricing Linux, self-hosting, emuladores"),
    ("Hobbies.Hardware", "Homelab e eletrônica"),
]
CONTATO = [
    ("GitHub", f"github.com/{USER}"),
    ("LinkedIn", "linkedin.com/in/paulo-henrique-campos-b5414a191"),
    # o email vem da variável de ambiente PERFIL_EMAIL (fora do código);
    # sem ela, a linha não aparece no card
    ("Email", os.environ.get("PERFIL_EMAIL", "")),
]
CONTATO = [(k, v) for k, v in CONTATO if v]
# ──────────────────────────────────────────────────────────────────────────

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets"
AVATAR = ASSETS / "avatar.json"
CACHE = ASSETS / "cache.json"

MESES = ["jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez"]


# ───────────────────────────────── dados ─────────────────────────────────
def get(url: str, raw: bool = False, accept: str = "application/vnd.github+json"):
    if not url.startswith("http"):
        url = "https://api.github.com" + url
    req = urllib.request.Request(url, headers={"Accept": accept, "User-Agent": "profile-readme-build"})
    token = os.environ.get("GITHUB_TOKEN")
    if token and "api.github.com" in url:
        req.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(req, timeout=30) as r:
        body = r.read().decode()
        return (r.status, body) if raw else json.loads(body)


def search_count(kind: str, q: str) -> int:
    for _ in range(3):
        try:
            return get(f"/search/{kind}?per_page=1&q=" + urllib.parse.quote(q))["total_count"]
        except urllib.error.HTTPError as e:
            if e.code in (403, 429):  # limite de busca: espera e tenta de novo
                time.sleep(20)
                continue
            raise
    return None  # falhou: quem chamou usa o valor salvo no cache


def search_repos(kind: str, q: str) -> set[str]:
    try:
        items = get(f"/search/{kind}?per_page=100&q=" + urllib.parse.quote(q))["items"]
    except urllib.error.HTTPError:
        return set()
    out = set()
    for it in items:
        if "repository" in it:
            out.add(it["repository"]["full_name"])
        elif "repository_url" in it:
            out.add(it["repository_url"].split("/repos/")[-1])
    return out


def calendar() -> tuple[int, dict[date, tuple[int, int]]]:
    """Lê a página pública de contribuições: {dia: (quantidade, nível 0-4)}."""
    html = get(f"https://github.com/users/{USER}/contributions", raw=True, accept="text/html")[1]
    tips = {}
    for m in re.finditer(r'<tool-tip[^>]*for="([^"]+)"[^>]*>([^<]*)<', html):
        n = re.match(r"\s*(\d[\d,]*) contribution", m.group(2))
        tips[m.group(1)] = int(n.group(1).replace(",", "")) if n else 0
    days = {}
    for m in re.finditer(r'<td[^>]*data-date="([\d-]+)"[^>]*>', html):
        tag = m.group(0)
        idm = re.search(r'id="([^"]+)"', tag)
        lvl = re.search(r'data-level="(\d)"', tag)
        d = date.fromisoformat(m.group(1))
        days[d] = (tips.get(idm.group(1) if idm else "", 0), int(lvl.group(1)) if lvl else 0)
    tot = re.search(r"([\d,]+)\s+contributions?\s+in the last year", re.sub(r"\s+", " ", html))
    total = int(tot.group(1).replace(",", "")) if tot else sum(c for c, _ in days.values())
    return total, days


def lines_of_code(repos: list[dict]) -> tuple[int, int] | None:
    add = dele = 0
    for r in repos:
        for attempt in range(6):
            status, body = get(f"/repos/{r['full_name']}/stats/contributors", raw=True)
            if status == 202:          # o GitHub ainda está calculando
                time.sleep(3)
                continue
            for c in json.loads(body or "[]") or []:
                if (c.get("author") or {}).get("login", "").lower() == USER.lower():
                    add += sum(w["a"] for w in c["weeks"])
                    dele += sum(w["d"] for w in c["weeks"])
            break
        else:
            return None
    return add, dele


def fetch() -> dict:
    """Busca tudo; se a API falhar (limite, rede), usa a última coleta salva."""
    try:
        d = _fetch()
    except (urllib.error.URLError, TimeoutError) as e:
        if not CACHE.exists() or "data" not in json.loads(CACHE.read_text()):
            raise
        print(f"aviso: API falhou ({e}); usando assets/cache.json")
        return from_json(json.loads(CACHE.read_text())["data"])
    CACHE.write_text(json.dumps({"loc": d["loc"], "data": to_json(d)}, ensure_ascii=False) + "\n")
    return d


def to_json(d: dict) -> dict:
    out = dict(d)
    out["user"] = {k: d["user"][k] for k in ("public_repos", "followers", "created_at")}
    out["days"] = {k.isoformat(): v for k, v in d["days"].items()}
    out["langs"] = dict(d["langs"])
    return out


def from_json(j: dict) -> dict:
    d = dict(j)
    d["days"] = {date.fromisoformat(k): tuple(v) for k, v in j["days"].items()}
    d["langs"] = Counter(j["langs"])
    d["loc"] = tuple(j["loc"])
    return d


def _fetch() -> dict:
    cache = json.loads(CACHE.read_text()) if CACHE.exists() else {}
    user = get(f"/users/{USER}")
    repos = [r for r in get(f"/users/{USER}/repos?per_page=100&type=owner") if not r["fork"]]
    code_repos = [r for r in repos if r["name"].lower() != USER.lower()]
    langs = Counter()
    for r in code_repos:
        langs.update(get(f"/repos/{r['full_name']}/languages"))
    total, days = calendar()
    since = (date.today() - timedelta(days=365)).isoformat()
    a = f"author:{USER}"
    d = {
        "user": user,
        "stars": sum(r["stargazers_count"] for r in repos),
        "langs": langs,
        "total": total,
        "days": days,
        "commits_all": search_count("commits", a),
        "commits_year": search_count("commits", f"{a} committer-date:>={since}"),
        "prs_all": search_count("issues", f"{a} type:pr"),
        "prs_year": search_count("issues", f"{a} type:pr created:>={since}"),
        "issues_all": search_count("issues", f"{a} type:issue"),
        "issues_year": search_count("issues", f"{a} type:issue created:>={since}"),
        "reviews_all": search_count("issues", f"reviewed-by:{USER} type:pr"),
        "reviews_year": search_count("issues", f"reviewed-by:{USER} type:pr created:>={since}"),
    }
    old = cache.get("data", {})
    for k, v in list(d.items()):
        if v is None:
            print(f"aviso: busca de {k} falhou; usando valor anterior")
            d[k] = old.get(k, 0)
    contrib_all = search_repos("commits", a) | search_repos("issues", a) | {r["full_name"] for r in repos}
    d["contributed_all"] = len(contrib_all)
    d["contributed_year"] = len(search_repos("commits", f"{a} committer-date:>={since}")
                                | search_repos("issues", f"{a} created:>={since}"))
    loc = lines_of_code(code_repos)
    d["loc"] = loc if loc else tuple(cache.get("loc", (0, 0)))
    return d


# ─────────────────────────────── utilidades ───────────────────────────────
def fmt(n: int) -> str:
    return f"{n:,}".replace(",", ".")


def uptime(created: datetime, now: datetime) -> str:
    y = now.year - created.year
    m = now.month - created.month
    dd = now.day - created.day
    if dd < 0:
        m -= 1
        prev = (now.replace(day=1) - timedelta(days=1))
        dd += prev.day
    if m < 0:
        y -= 1
        m += 12
    parts = [f"{y} ano{'s' if y != 1 else ''}", f"{m} {'mês' if m == 1 else 'meses'}", f"{dd} dia{'s' if dd != 1 else ''}"]
    return ", ".join(parts)


def longest_streak(days: dict) -> int:
    best = cur = 0
    for d in sorted(days):
        cur = cur + 1 if days[d][0] > 0 else 0
        best = max(best, cur)
    return best


def rank(d: dict) -> tuple[str, float]:
    """Mesma fórmula do github-readme-stats."""
    def exp_cdf(x): return 1 - 2 ** -x
    def log_cdf(x): return x / (1 + x)
    parts = [(2, exp_cdf(d["commits_all"] / 250)), (3, exp_cdf(d["prs_all"] / 50)),
             (1, exp_cdf(d["issues_all"] / 25)), (1, exp_cdf(d["reviews_all"] / 2)),
             (4, log_cdf(d["stars"] / 50)), (1, log_cdf(d["user"]["followers"] / 10))]
    r = 1 - sum(w * v for w, v in parts) / sum(w for w, _ in parts)
    pct = r * 100
    for t, lv in zip([1, 12.5, 25, 37.5, 50, 62.5, 75, 87.5, 100], ["S", "A+", "A", "A-", "B+", "B", "B-", "C+", "C"]):
        if pct <= t:
            return lv, pct
    return "C", pct


# ──────────────────────────────── temas ──────────────────────────────────
THEMES = {
    "dark": {
        "mode": "dark", "bg": "#161b22", "card": "#0d1117", "border": "#30363d", "text": "#e6edf3", "muted": "#8b949e",
        "faint": "#6e7681", "empty": "#161b22", "line": "#21262d",
        "key": "#ffa657", "value": "#a5d6ff", "cc": "#616e7f", "add": "#3fb950", "del": "#f85149",
        "eye": "#f0b72f", "ascii": "#c9d1d9",
        "hues": ["#8fb4ff", "#7ee0a8", "#f2c26b", "#c9a2ff", "#6fd6e6", "#ff9a85"],
        "levels": [0.28, 0.48, 0.72, 1.0],
    },
    "light": {
        "mode": "light", "bg": "#f6f8fa", "card": "#ffffff", "border": "#d0d7de", "text": "#1f2328", "muted": "#656d76",
        "faint": "#8c959f", "empty": "#ebedf0", "line": "#eaeef2",
        "key": "#953800", "value": "#0a3069", "cc": "#c2cfde", "add": "#1a7f37", "del": "#cf222e",
        "eye": "#bf8700", "ascii": "#24292f",
        "hues": ["#3b6fd4", "#2e9e62", "#c68a1c", "#8a55d6", "#1f9bb0", "#d4543b"],
        "levels": [0.32, 0.52, 0.76, 1.0],
    },
}


def mix(c1: str, c2: str, k: float) -> str:
    a = [int(c1[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(c2[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(x + (y - x) * k):02x}" for x, y in zip(a, b))


def hue_css(t: dict) -> str:
    """Classes .f1-.f4 (fill) e .s1-.s4 (stroke) que trocam de tom devagar."""
    css = []
    n = len(t["hues"])
    for lv, k in enumerate(t["levels"], 1):
        cols = [mix(t["card"], h, k) for h in t["hues"]]
        for prop, pre in (("fill", "f"), ("stroke", "s")):
            frames = []
            for i, c in enumerate(cols):
                frames.append(f"{i / n * 100:.2f}%{{{prop}:{c}}}")
                frames.append(f"{(i + 0.55) / n * 100:.2f}%{{{prop}:{c}}}")
            frames.append(f"100%{{{prop}:{cols[0]}}}")
            css.append(f"@keyframes {pre}{lv}{{{''.join(frames)}}}")
            css.append(f".{pre}{lv}{{{prop}:{cols[0]};animation:{pre}{lv} 72s ease-in-out infinite}}")
    return "\n".join(css)


CARD_CSS = """
.t{font:600 14px -apple-system,BlinkMacSystemFont,'Segoe UI',Helvetica,Arial,sans-serif;fill:%(text)s}
.l{font:400 12px -apple-system,BlinkMacSystemFont,'Segoe UI',Helvetica,Arial,sans-serif;fill:%(muted)s}
.lb{font:400 13px -apple-system,BlinkMacSystemFont,'Segoe UI',Helvetica,Arial,sans-serif;fill:%(muted)s}
.big{font:700 28px ui-monospace,SFMono-Regular,Menlo,Consolas,'Liberation Mono',monospace;fill:%(text)s}
.v{font:700 13px ui-monospace,SFMono-Regular,Menlo,Consolas,'Liberation Mono',monospace;fill:%(text)s}
.m{font:400 10px ui-monospace,SFMono-Regular,Menlo,Consolas,'Liberation Mono',monospace;fill:%(faint)s}
.card{fill:%(card)s;stroke:%(border)s}
.ic{fill:none;stroke:%(muted)s;stroke-width:1.5;stroke-linecap:round;stroke-linejoin:round}
.e{fill:%(empty)s}
.rise{animation:rise .8s cubic-bezier(.2,.7,.2,1) backwards}
.pop{animation:pop .5s cubic-bezier(.2,.7,.2,1) backwards}
.grow{transform-box:fill-box;transform-origin:50%% 100%%;animation:grow .9s cubic-bezier(.2,.7,.2,1) backwards}
.growx{transform-box:fill-box;transform-origin:0 50%%;animation:growx 1s cubic-bezier(.6,0,.2,1) backwards}
@keyframes rise{from{opacity:0;transform:translateY(6px)}}
@keyframes pop{from{opacity:0}}
@keyframes grow{from{transform:scaleY(0)}}
@keyframes growx{from{transform:scaleX(0)}}
"""


def card_svg(t: dict, w: int, h: int, body: str, extra_css: str = "") -> str:
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}">\n'
            f'<style>{CARD_CSS % t}{hue_css(t)}{extra_css}</style>\n'
            f'<g class="rise"><rect class="card" x=".5" y=".5" width="{w - 1}" height="{h - 1}" rx="12"/>\n{body}</g>\n</svg>\n')


# ─────────────────────────────── neofetch ────────────────────────────────
L = 61     # largura (em caracteres) da coluna de informações
CW = 8.8   # largura de um caractere (Consolas 16px); textLength trava isso em qualquer fonte


def leader(key: str, value: str, width: int, prefix: str = ". ") -> list[tuple[str, str]]:
    dots = max(1, width - len(prefix) - len(key) - 1 - len(value) - 2)
    return [("cc", prefix), ("key", key), ("", ":"), ("cc", " " + "." * dots + " "), ("value", value)]


def header(title: str, first: bool = False) -> list[tuple[str, str]]:
    head = title + " " if first else "- " + title + " "
    return [("", head), ("", "-" + "—" * (L - len(head) - 4) + "-—-")]


def neofetch_lines(d: dict, now: datetime) -> list[list[tuple[str, str]]]:
    u = d["user"]
    top = [k for k, _ in d["langs"].most_common(4)] or ["—"]
    inicio = (datetime(NASCIMENTO.year, NASCIMENTO.month, NASCIMENTO.day, tzinfo=timezone.utc) if NASCIMENTO
              else datetime.fromisoformat(u["created_at"].replace("Z", "+00:00")))
    auto = {"Uptime": uptime(inicio, now),
            "Linguagens.Programação": ", ".join(top)}
    out = [header(TAG, first=True)]
    for item in INFO:
        out.append([("cc", ". ")] if item is None else leader(item[0], item[1] or auto.get(item[0], "—"), L))
    out.append([("cc", ". ")])
    out.append(header("Contato"))
    for k, v in CONTATO:
        out.append(leader(k, v, L))
    out.append([])
    out.append(header("GitHub Stats"))
    w1 = 37
    left = leader("Repos", f"{u['public_repos']} {{Contribuiu: {d['contributed_all']}}}", w1)
    out.append(left + [("", " | ")] + leader("Estrelas", fmt(d["stars"]), L - w1 - 3, prefix=""))
    left = leader("Commits", fmt(d["commits_all"]), w1)
    out.append(left + [("", " | ")] + leader("Seguidores", fmt(u["followers"]), L - w1 - 3, prefix=""))
    a, de = d["loc"]
    tail = f"{fmt(a - de)} ( "
    seg = leader("Linhas de código", tail + f"{fmt(a)}++, {fmt(de)}-- )", L)
    seg = seg[:-1] + [("value", tail), ("add", f"{fmt(a)}++"), ("", ", "), ("del", f"{fmt(de)}--"), ("", " )")]
    out.append(seg)
    return out


def fit(chars: int) -> str:
    return f'textLength="{chars * CW:.1f}" lengthAdjust="spacingAndGlyphs"'


def neofetch_svg(d: dict, t: dict, now: datetime) -> str:
    av = json.loads(AVATAR.read_text(encoding="utf-8"))
    art, (acw, alh) = av["lines"][t["mode"]], av["cell"]
    runs = av.get("runs", {}).get(t["mode"])  # sem "runs" = arte sem cor
    info = neofetch_lines(d, now)
    lh, y0, top = 20, 30, 15
    art_w = max(len(a) for a in art) * acw
    x_info = top + art_w + 16
    height = max(y0 + (len(info) - 1) * lh + 26, round(top + len(art) * alh + top))
    width = round(x_info + L * CW + 15)
    art_y = (height - len(art) * alh) / 2  # centraliza a arte na vertical
    rows = []
    for i, line in enumerate(art):
        if not line.strip():
            continue
        y = f"{art_y + alh * 0.85 + i * alh:.1f}"
        if runs is None:
            # uma linha inteira num <text>; textLength trava a largura das colunas
            rows.append(f'<text x="{top}" y="{y}" class="art" textLength="{len(line) * acw:.1f}" '
                        f'lengthAdjust="spacingAndGlyphs">{escape(line)}</text>')
            continue
        # cada trecho colorido é posicionado pela própria coluna (x exato)
        spans = "".join(f'<tspan x="{top + a * acw:.1f}" fill="{c}">{escape(line[a:b])}</tspan>'
                        for a, b, c in runs[i] if line[a:b].strip())
        rows.append(f'<text y="{y}" class="art">{spans}</text>')
    for i, segs in enumerate(info):
        if not segs:
            continue
        spans = "".join(f'<tspan class="{c}">{escape(s)}</tspan>' if c else escape(s) for c, s in segs)
        rows.append(f'<text x="{x_info:.1f}" y="{y0 + i * lh}" {fit(sum(len(s) for _, s in segs))}>{spans}</text>')
    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" font-family="ConsolasFallback,Consolas,'SFMono-Regular',Menlo,'DejaVu Sans Mono','Liberation Mono',monospace" font-size="16px">
<style>
@font-face {{ src: local('Consolas'), local('Consolas Bold'); font-family: 'ConsolasFallback'; font-display: swap; -webkit-size-adjust: 109%; size-adjust: 109%; }}
.key {{fill: {t["key"]};}} .value {{fill: {t["value"]};}} .add {{fill: {t["add"]};}} .del {{fill: {t["del"]};}}
.cc {{fill: {t["cc"]};}} .art {{font-size: {alh:g}px; font-weight: bold; fill: {t["ascii"]};}} .eye {{fill: {t["eye"]};}}
text, tspan {{white-space: pre;}}
</style>
<rect width="{width}" height="{height}" fill="{t["bg"]}" rx="15"/>
<g fill="{t["text"]}">
{chr(10).join(rows)}
</g>
</svg>
'''


# ──────────────────────────────── gráficos ───────────────────────────────
def stats_svg(d: dict, t: dict, now: datetime) -> str:
    w, h = 840, 250
    u = d["user"]
    nums = [(fmt(d["total"]), "contribuições"), (fmt(u["public_repos"]), "repos públicos"),
            (fmt(d["stars"]), "estrelas"), (fmt(u["followers"]), "seguidores"),
            (f"{longest_streak(d['days'])}d", "maior sequência")]
    b = []
    for i, (v, lab) in enumerate(nums):
        x = 24 + i * 158.5
        b.append(f'<g class="pop" style="animation-delay:{0.15 + i * 0.08:.2f}s">'
                 f'<text class="big" x="{x:.1f}" y="63">{v}</text><text class="l" x="{x:.1f}" y="85">{lab}</text></g>')
    b.append(f'<rect x="24" y="101" width="{w - 48}" height="1" fill="{t["line"]}"/>')

    # heatmap: 53 semanas x 7 dias
    days = d["days"]
    if days:
        last = max(days)
        start = last - timedelta(days=(last.weekday() + 1) % 7 + 52 * 7)
        pitch, cell = 14.95, 11
        cols = defaultdict(list)
        for dd, (cnt, lvl) in days.items():
            if dd < start:
                continue
            wk, wd = (dd - start).days // 7, (dd.weekday() + 1) % 7
            cls = f"f{lvl}" if lvl else "e"
            cols[wk].append(f'<rect class="{cls}" x="{24 + wk * pitch:.1f}" y="{116 + wd * pitch:.1f}" '
                            f'width="{cell}" height="{cell}" rx="2"><title>{dd.strftime("%d/%m/%Y")}: {cnt}</title></rect>')
        for wk in sorted(cols):
            b.append(f'<g class="pop" style="animation-delay:{0.5 + wk * 0.018:.3f}s">{"".join(cols[wk])}</g>')
    stamp = f"{now.day} {MESES[now.month - 1]} {now.year}"
    b.append(f'<text class="m" x="24" y="233">últimos 12 meses · atualizado em {stamp}</text>')
    lx = w - 24
    b.append(f'<text class="m" x="{lx}" y="233" text-anchor="end">mais</text>')
    for k, cls in enumerate(reversed(["e", "f1", "f2", "f3", "f4"])):
        b.append(f'<rect class="{cls}" x="{lx - 40 - k * 14}" y="224" width="10" height="10" rx="2"/>')
    b.append(f'<text class="m" x="{lx - 40 - 4 * 14 - 6}" y="233" text-anchor="end">menos</text>')
    return card_svg(t, w, h, "\n".join(b))


ICONS = {  # ícones 16x16 desenhados à mão (traço)
    "commit": '<circle cx="8" cy="8" r="3"/><path d="M1 8h4M11 8h4"/>',
    "pr": '<circle cx="4" cy="3.5" r="1.8"/><circle cx="4" cy="12.5" r="1.8"/><circle cx="12" cy="12.5" r="1.8"/>'
          '<path d="M4 5.3v5.4M12 10.7V6.5a2 2 0 0 0-2-2H7.5M9 3l-1.5 1.5L9 6"/>',
    "issue": '<circle cx="8" cy="8" r="6"/><circle cx="8" cy="8" r="1" fill="currentColor"/>',
    "review": '<path d="M1.5 8S4 3.5 8 3.5 14.5 8 14.5 8 12 12.5 8 12.5 1.5 8 1.5 8z"/><circle cx="8" cy="8" r="2"/>',
    "repo": '<path d="M3 13.5V3a1.5 1.5 0 0 1 1.5-1.5H13v10H4.5A1.5 1.5 0 0 0 3 13a1.5 1.5 0 0 0 1.5 1.5H13"/>',
}


def ghstats_svg(d: dict, t: dict, now: datetime) -> str:
    w, h = 840, 220
    b = ['<text class="t" x="24" y="34">estatísticas</text>',
         '<text class="m" x="286" y="34" text-anchor="end">último ano</text>']
    rows = [("commit", "commits", d["commits_year"]), ("pr", "pull requests", d["prs_year"]),
            ("issue", "issues", d["issues_year"]), ("review", "code reviews", d["reviews_year"]),
            ("repo", "contribuiu em", d["contributed_year"])]
    for i, (ic, lab, v) in enumerate(rows):
        y = 66 + i * 30
        b.append(f'<g class="pop" style="animation-delay:{0.2 + i * 0.07:.2f}s">'
                 f'<g class="ic" transform="translate(24,{y - 12})">{ICONS[ic]}</g>'
                 f'<text class="lb" x="52" y="{y}">{lab}</text>'
                 f'<text class="v" x="286" y="{y}" text-anchor="end">{fmt(v)}</text></g>')
    b.append(f'<rect x="305" y="24" width="1" height="{h - 48}" fill="{t["line"]}"/>')

    # rank em anel
    lv, pct = rank(d)
    cx, cy, r = 372, 112, 44
    circ = 2 * math.pi * r
    prog = max(0.04, min(1, 1 - pct / 100))
    b.append('<text class="t" x="372" y="34" text-anchor="middle">rank</text>')
    b.append(f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="none" stroke="{t["line"]}" stroke-width="7"/>')
    b.append(f'<circle class="s3" cx="{cx}" cy="{cy}" r="{r}" fill="none" stroke-width="7" stroke-linecap="round" '
             f'stroke-dasharray="{circ:.1f}" stroke-dashoffset="{circ * (1 - prog):.1f}" transform="rotate(-90 {cx} {cy})" '
             f'style="animation:s3 72s ease-in-out infinite,ring 1.4s cubic-bezier(.2,.7,.2,1) .3s backwards"/>')
    b.append(f'<text x="{cx}" y="{cy + 10}" text-anchor="middle" style="font:700 28px -apple-system,BlinkMacSystemFont,\'Segoe UI\',Helvetica,Arial,sans-serif;fill:{t["text"]}">{lv}</text>')
    b.append(f'<text class="m" x="{cx}" y="191" text-anchor="middle">top {max(1, round(pct))}%</text>')
    b.append(f'<rect x="439" y="24" width="1" height="{h - 48}" fill="{t["line"]}"/>')

    # contribuições por mês (últimos 12)
    b.append('<text class="t" x="466" y="34">contribuições por mês</text>')
    months = []
    y_, m_ = now.year, now.month
    for _ in range(12):
        months.append((y_, m_))
        m_ -= 1
        if m_ == 0:
            y_, m_ = y_ - 1, 12
    months.reverse()
    per = Counter()
    for dd, (cnt, _) in d["days"].items():
        per[(dd.year, dd.month)] += cnt
    vals = [per[m] for m in months]
    top = max(vals) or 1
    base, hmax, x0, pitch, bw = 176, 112, 470, 29, 21
    for i, ((yy, mm), v) in enumerate(zip(months, vals)):
        x = x0 + i * pitch
        bh = max(3, v / top * hmax)
        lvl = 4 if v == top and v else 3 if v else 1
        b.append(f'<rect class="f{lvl} grow" x="{x}" y="{base - bh:.1f}" width="{bw}" height="{bh:.1f}" rx="3" '
                 f'style="animation:f{lvl} 72s ease-in-out infinite,grow .9s cubic-bezier(.2,.7,.2,1) {0.3 + i * 0.05:.2f}s backwards">'
                 f'<title>{MESES[mm - 1]}/{yy}: {v}</title></rect>')
        if v == top and v:
            b.append(f'<text class="m" x="{x + bw / 2}" y="{base - bh - 6:.1f}" text-anchor="middle" style="fill:{t["text"]}">{fmt(v)}</text>')
        b.append(f'<text class="m" x="{x + bw / 2}" y="191" text-anchor="middle">{MESES[mm - 1][0]}</text>')
    css = f"@keyframes ring{{from{{stroke-dashoffset:{circ:.1f}}}}}"
    return card_svg(t, w, h, "\n".join(b), css)


def langs_svg(d: dict, t: dict) -> str:
    w, h = 840, 112
    total = sum(d["langs"].values())
    top = d["langs"].most_common(6)
    b = ['<text class="t" x="24" y="30">linguagens</text>',
         '<text class="m" x="816" y="30" text-anchor="end">por bytes de código nos repositórios</text>']
    if not total:
        b.append('<text class="l" x="24" y="70">ainda sem dados de linguagens</text>')
        return card_svg(t, w, h, "\n".join(b))
    rest = total - sum(v for _, v in top)
    items = top + ([("Outras", rest)] if rest else [])
    b.append('<clipPath id="bar"><rect x="24" y="44" width="792" height="8" rx="4"/></clipPath><g clip-path="url(#bar)">')
    x = 24.0
    lvls = [4, 3, 2, 1, 1, 1, 1]
    for i, (name, v) in enumerate(items):
        sw = v / total * 792
        b.append(f'<rect class="f{lvls[i]}" x="{x:.2f}" y="44" width="{max(0, sw - 2):.2f}" height="8" rx="2" '
                 f'style="transform-box:fill-box;transform-origin:0 50%;animation:f{lvls[i]} 72s ease-in-out infinite,'
                 f'growx 1s cubic-bezier(.6,0,.2,1) {0.1 + i * 0.12:.2f}s backwards"/>')
        x += sw
    b.append('</g>')
    x = 24.0
    for i, (name, v) in enumerate(items):
        pct = f"{v / total * 100:.1f}%".replace(".", ",")
        b.append(f'<g class="pop" style="animation-delay:{0.4 + i * 0.08:.2f}s">'
                 f'<circle class="f{lvls[i]}" cx="{x + 4:.1f}" cy="80" r="4"/>'
                 f'<text class="lb" x="{x + 14:.1f}" y="84" style="fill:{t["text"]}">{escape(name)}'
                 f'<tspan class="m" dx="6">{pct}</tspan></text></g>')
        x += 34 + len(name) * 7.8 + len(pct) * 6.2
    return card_svg(t, w, h, "\n".join(b))


def main() -> None:
    now = datetime.now(timezone.utc)
    d = fetch()
    ASSETS.mkdir(exist_ok=True)
    for mode, t in THEMES.items():
        (ASSETS / f"neofetch-{mode}.svg").write_text(neofetch_svg(d, t, now), encoding="utf-8")
        (ASSETS / f"stats-{mode}.svg").write_text(stats_svg(d, t, now), encoding="utf-8")
        (ASSETS / f"ghstats-{mode}.svg").write_text(ghstats_svg(d, t, now), encoding="utf-8")
        (ASSETS / f"langs-{mode}.svg").write_text(langs_svg(d, t), encoding="utf-8")
    lv, pct = rank(d)
    print(f"ok: {d['total']} contribuições, {d['commits_all']} commits, rank {lv} (top {pct:.0f}%), "
          f"LOC +{d['loc'][0]}/-{d['loc'][1]}")


if __name__ == "__main__":
    main()
