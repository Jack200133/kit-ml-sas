"""Gráficos SVG para los reportes: sin internet, sin imágenes y sin otra dependencia.

Cada gráfico trae su tabla: quien no pueda ver los colores, o reciba el reporte por un correo
que quita el dibujo, lee los mismos números. Los colores siguen a la serie y nunca cambian de
dueño: el modelo es siempre azul, lo real naranja y la línea base verde agua.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Callable, Sequence
from html import escape

Formato = Callable[[float], str]

COLOR = {"modelo": 1, "real": 2, "base": 3}
_ANCHO = 720

ESTILO = """
:root{color-scheme:light;--plano:#f9f9f9;--fondo:#ffffff;--tinta:#191919;--tenue:#666666;
--linea:#e7e7e7;--eje:#c2c2c2;--borde:rgba(11,11,11,.10);--s1:#257de0;--s2:#f47230;--s3:#00b894;
--bien:#0aac23;--aviso:#fbb315;--mal:#dc3c3d}
@media (prefers-color-scheme:dark){:root{color-scheme:dark;--plano:#0b0b0b;--fondo:#191919;
--tinta:#efefef;--tenue:#9c9c9c;--linea:#303030;--eje:#474747;--borde:rgba(255,255,255,.10);
--s1:#338ced;--s2:#e76624;--s3:#00a888}}
*{box-sizing:border-box}
body{margin:0;background:var(--plano);color:var(--tinta);
font:16px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif}
main{max-width:920px;margin:0 auto;padding:24px 16px 48px}
h1{font-size:26px;line-height:1.25;margin:0 0 4px}h2{font-size:18px;margin:32px 0 8px}
p{margin:8px 0}.tenue{color:var(--tenue)}
.tarjeta{background:var(--fondo);border:1px solid var(--borde);border-radius:10px;
padding:16px;margin:12px 0}
.cifras{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px;
margin:16px 0}
.cifra{background:var(--fondo);border:1px solid var(--borde);border-radius:10px;padding:14px 16px}
.cifra .nombre{color:var(--tenue);font-size:14px}.cifra .valor{font-size:28px;font-weight:600}
.cifra .nota{color:var(--tenue);font-size:13px}
.estado{display:inline-flex;align-items:center;gap:8px;font-weight:600;padding:6px 12px;
border-radius:999px;border:1px solid var(--borde);background:var(--fondo)}
.estado svg{width:18px;height:18px;flex:none}
figure{margin:0;position:relative;min-width:0}figcaption{font-weight:600}
figure .sub{color:var(--tenue);font-size:14px;margin:0 0 8px}
.lienzo{overflow-x:auto;overflow-y:hidden}
svg.grafico{display:block;width:100%;min-width:600px;height:auto}
svg.grafico:focus-visible{outline:2px solid var(--s1);outline-offset:4px;border-radius:4px}
svg text{fill:var(--tenue);font-size:12px;font-variant-numeric:tabular-nums}
svg text.fuerte{fill:var(--tinta);font-weight:600}
svg text.sobre{paint-order:stroke;stroke:var(--fondo);stroke-width:5px;stroke-linejoin:round}
.leyenda{display:flex;flex-wrap:wrap;gap:4px 16px;font-size:14px;color:var(--tenue);margin:4px 0}
.leyenda i{display:inline-block;width:16px;height:3px;border-radius:2px;margin-right:6px;
vertical-align:middle}
.flotante{position:absolute;pointer-events:none;background:var(--fondo);color:var(--tinta);
border:1px solid var(--borde);border-radius:8px;box-shadow:0 4px 16px rgba(0,0,0,.18);
padding:8px 10px;font-size:13px;min-width:120px;display:none;z-index:2}
.flotante b{font-variant-numeric:tabular-nums}.flotante span{color:var(--tenue)}
.flotante i{display:inline-block;width:12px;height:3px;border-radius:2px;margin-right:6px;
vertical-align:middle}
.ancha{overflow-x:auto}
table{border-collapse:collapse;width:100%;font-size:14px}
th,td{text-align:left;padding:6px 10px;border-bottom:1px solid var(--linea);vertical-align:top}
th{color:var(--tenue);font-weight:600}
td.n,th.n{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
details{margin-top:8px}summary{cursor:pointer;color:var(--tenue);font-size:14px}
ul{padding-left:20px;margin:8px 0}li{margin:4px 0}
code{font-family:ui-monospace,Consolas,monospace;font-size:.9em}
@media print{body{background:#fff}.tarjeta,.cifra{break-inside:avoid}}
"""

GUION = """
document.querySelectorAll('figure[data-puntos]').forEach(function(f){
  var d=JSON.parse(f.dataset.puntos),svg=f.querySelector('svg.grafico'),
      caja=f.querySelector('.flotante'),guia=svg.querySelector('.guia'),actual=-1,
      lienzo=f.querySelector('.lienzo');
  if(d.eje==='x')lienzo.scrollLeft=lienzo.scrollWidth;  // en el teléfono, lo más reciente primero
  function mostrar(i){
    if(i<0||i>=d.x.length)return;actual=i;caja.textContent='';
    var t=document.createElement('span');t.textContent=d.x[i];caja.appendChild(t);
    d.series.forEach(function(s){
      if(s.textos[i]===null)return;
      var r=document.createElement('div'),k=document.createElement('i'),
          v=document.createElement('b'),n=document.createElement('span');
      k.style.background='var(--s'+s.color+')';v.textContent=s.textos[i];n.textContent=' '+s.nombre;
      r.appendChild(k);r.appendChild(v);r.appendChild(n);caja.appendChild(r);});
    caja.style.display='block';
    var m=svg.getBoundingClientRect(),g=f.getBoundingClientRect(),e=m.width/d.ancho,
        x=d.px[i]*e+m.left-g.left,y=d.py[i]*e+m.top-g.top;
    x=d.eje==='x'?x+12:x-caja.offsetWidth-12;
    caja.style.left=Math.max(4,Math.min(g.width-caja.offsetWidth-4,x))+'px';
    caja.style.top=Math.max(0,y-caja.offsetHeight-8)+'px';
    if(guia){guia.setAttribute('x1',d.px[i]);guia.setAttribute('x2',d.px[i]);guia.style.opacity=1;}
    svg.querySelectorAll('.barra').forEach(function(b,j){b.style.opacity=j===i?1:.55;});
  }
  function ocultar(){caja.style.display='none';if(guia)guia.style.opacity=0;
    svg.querySelectorAll('.barra').forEach(function(b){b.style.opacity=1;});}
  svg.addEventListener('pointermove',function(ev){
    var m=svg.getBoundingClientRect(),e=d.ancho/m.width,
        p=d.eje==='x'?(ev.clientX-m.left)*e:(ev.clientY-m.top)*e,
        c=d.eje==='x'?d.px:d.py,mejor=0;
    c.forEach(function(v,i){if(Math.abs(v-p)<Math.abs(c[mejor]-p))mejor=i;});mostrar(mejor);});
  svg.addEventListener('pointerleave',ocultar);svg.addEventListener('blur',ocultar);
  svg.addEventListener('focus',function(){mostrar(actual<0?d.x.length-1:actual);});
  svg.addEventListener('keydown',function(ev){
    var paso={ArrowRight:1,ArrowDown:1,ArrowLeft:-1,ArrowUp:-1}[ev.key];
    if(paso){ev.preventDefault();mostrar(Math.max(0,Math.min(d.x.length-1,actual+paso)));}});
});
"""


# --- piezas ---------------------------------------------------------------------------------


def _marcas(bajo: float, alto: float, cuantas: int = 5) -> list[float]:
    """Valores redondos para el eje."""
    if not (math.isfinite(bajo) and math.isfinite(alto)) or alto <= bajo:
        return [bajo]
    bruto = (alto - bajo) / cuantas
    magnitud = 10 ** math.floor(math.log10(bruto))
    paso = next(m * magnitud for m in (1, 2, 2.5, 5, 10) if m * magnitud >= bruto * 0.999)
    primero = math.floor(bajo / paso) * paso
    marcas = [primero]
    while marcas[-1] < alto - paso * 1e-6:
        marcas.append(marcas[-1] + paso)
    return marcas


def _de_eje(marcas: Sequence[float], formato: Formato) -> list[str]:
    """Etiquetas del eje, sin decimales que sean puros ceros: ``40%`` y no ``40.0%``."""
    textos = [formato(m) for m in marcas]
    cortos = [re.sub(r"\.0+(?=%|$)", "", t) for t in textos]
    return cortos if all("." not in t for t in cortos) else textos


def _ancho_texto(texto: str) -> float:
    """Ancho aproximado a 12 px. Por arriba: cada equipo usa otra letra, y un número se corta."""
    return 7.4 * len(texto) + 4.5 * texto.count("%")


def _recortar(texto: str, ancho: float) -> str:
    caben = max(4, int(ancho / 6.7))
    return texto if len(texto) <= caben else texto[: caben - 1].rstrip() + "…"


def tabla_html(
    encabezados: Sequence[str], filas: Sequence[Sequence[str]], numericas: Sequence[int] = ()
) -> str:
    """Tabla con los números alineados a la derecha."""

    def celda(etiqueta: str, i: int, valor: str) -> str:
        clase = ' class="n"' if i in numericas else ""
        return f"<{etiqueta}{clase}>{escape(str(valor))}</{etiqueta}>"

    cabeza = "".join(celda("th", i, v) for i, v in enumerate(encabezados))
    cuerpo = "".join(
        "<tr>" + "".join(celda("td", i, v) for i, v in enumerate(fila)) + "</tr>" for fila in filas
    )
    return (
        f'<div class="ancha"><table><thead><tr>{cabeza}</tr></thead>'
        f"<tbody>{cuerpo}</tbody></table></div>"
    )


def _figura(titulo: str, sub: str, leyenda: str, svg: str, puntos: dict, tabla: str) -> str:
    datos = escape(json.dumps(puntos, ensure_ascii=False), quote=True)
    subtitulo = f'<p class="sub">{escape(sub)}</p>' if sub else ""
    return (
        f'<figure class="tarjeta" data-puntos="{datos}"><figcaption>{escape(titulo)}</figcaption>'
        f'{subtitulo}{leyenda}<div class="lienzo">{svg}</div>'
        '<div class="flotante" aria-hidden="true"></div>'
        f"<details><summary>Ver los números en una tabla</summary>{tabla}</details></figure>"
    )


# --- barras ---------------------------------------------------------------------------------


def barras(
    titulo: str,
    nombres: Sequence[str],
    valores: Sequence[float],
    formato: Formato,
    sub: str = "",
    encabezado: str = "Valor",
    referencia: tuple[str, float] | None = None,
) -> str:
    """Barras horizontales de una sola serie, con el valor en la punta.

    ``referencia`` dibuja una línea punteada con nombre y número (un límite, la línea base).
    """
    if not nombres:
        return ""
    limpios = [v if math.isfinite(v) else 0.0 for v in valores]
    izquierda = min(230.0, max(_ancho_texto(n) for n in nombres) + 14)
    alto_fila, grosor, arriba = 30, 18, 26 if referencia else 6
    maximo = max([*limpios, referencia[1] if referencia else 0.0, 1e-12])
    derecha = max(_ancho_texto(formato(v)) for v in limpios) + 12
    escala = (_ANCHO - izquierda - derecha) / maximo
    alto = arriba + alto_fila * len(nombres) + 6

    piezas, px, py = [], [], []
    for i, (nombre, valor) in enumerate(zip(nombres, limpios, strict=True)):
        y = arriba + i * alto_fila + (alto_fila - grosor) / 2
        largo = max(0.0, valor) * escala
        radio = min(4.0, largo / 2)
        x0 = izquierda
        piezas.append(
            f'<path class="barra" fill="var(--s1)" d="M{x0:.1f},{y:.1f}h{largo - radio:.1f}'
            f"q{radio:.1f},0 {radio:.1f},{radio:.1f}v{grosor - 2 * radio:.1f}"
            f'q0,{radio:.1f} {-radio:.1f},{radio:.1f}h{-(largo - radio):.1f}z"/>'
        )
        medio = y + grosor / 2 + 4
        visible = escape(_recortar(nombre, izquierda - 10))
        piezas.append(f'<text x="{x0 - 8:.1f}" y="{medio:.1f}" text-anchor="end">{visible}</text>')
        piezas.append(
            f'<text class="fuerte" x="{x0 + largo + 6:.1f}" y="{medio:.1f}">'
            f"{escape(formato(valores[i]))}</text>"
        )
        px.append(round(x0 + largo, 1))
        py.append(round(y + grosor / 2, 1))
    piezas.append(
        f'<line x1="{izquierda:.1f}" x2="{izquierda:.1f}" y1="{arriba}" y2="{alto - 6}" '
        'stroke="var(--eje)"/>'
    )
    filas = [[n, formato(v)] for n, v in zip(nombres, valores, strict=True)]
    if referencia:
        x = izquierda + referencia[1] * escala
        etiqueta = f"{referencia[0]}: {formato(referencia[1])}"
        ancla = "end" if x + _ancho_texto(etiqueta) / 2 > _ANCHO else "middle"
        piezas.append(
            f'<line x1="{x:.1f}" x2="{x:.1f}" y1="{arriba - 4}" y2="{alto - 6}" '
            'stroke="var(--tenue)" stroke-width="1.5" stroke-dasharray="6 4"/>'
            f'<text x="{x:.1f}" y="{arriba - 10}" text-anchor="{ancla}">{escape(etiqueta)}</text>'
        )
        filas.append([referencia[0], formato(referencia[1])])
    svg = (
        f'<svg class="grafico" viewBox="0 0 {_ANCHO} {alto}" role="img" tabindex="0" '
        f'aria-label="{escape(titulo, quote=True)}">{"".join(piezas)}</svg>'
    )
    puntos = {
        "ancho": _ANCHO,
        "eje": "y",
        "x": list(nombres),
        "px": px,
        "py": py,
        "series": [{"nombre": encabezado, "color": 1, "textos": [formato(v) for v in valores]}],
    }
    return _figura(titulo, sub, "", svg, puntos, tabla_html(["", encabezado], filas, [1]))


# --- líneas ---------------------------------------------------------------------------------


def lineas(
    titulo: str,
    equis: Sequence[str],
    series: Sequence[tuple[str, str, Sequence[float]]],
    formato: Formato,
    sub: str = "",
    limite: tuple[str, float] | None = None,
    desde_cero: bool = True,
    encabezado: str = "Período",
) -> str:
    """Una o más líneas sobre el mismo eje. Cada serie es ``(nombre, papel, valores)``.

    ``papel`` es ``modelo``, ``real`` o ``base`` y decide el color.
    """
    todos = [v for _, _, vs in series for v in vs if math.isfinite(v)]
    if not todos or not equis:
        return ""
    if limite:
        todos.append(limite[1])
    bajo = 0.0 if desde_cero and min(todos) >= 0 else min(todos)
    marcas = _marcas(bajo, max(todos) or 1.0)
    bajo, alto_valor = marcas[0], marcas[-1]
    etiquetas = _de_eje(marcas, formato)
    izquierda = max(*(_ancho_texto(e) + 12 for e in etiquetas), _ancho_texto(equis[0]) / 2)
    arriba, plano, abajo = 12, 220, 28
    derecha = 70.0
    ancho = _ANCHO - izquierda - derecha
    alto = arriba + plano + abajo

    def x_de(i: int) -> float:
        return izquierda + (ancho / 2 if len(equis) == 1 else ancho * i / (len(equis) - 1))

    def y_de(v: float) -> float:
        return arriba + plano * (1 - (v - bajo) / ((alto_valor - bajo) or 1.0))

    piezas = []
    for marca, etiqueta in zip(marcas, etiquetas, strict=True):
        y = y_de(marca)
        color = "var(--eje)" if marca == marcas[0] else "var(--linea)"
        piezas.append(
            f'<line x1="{izquierda:.1f}" x2="{izquierda + ancho:.1f}" y1="{y:.1f}" y2="{y:.1f}" '
            f'stroke="{color}"/><text x="{izquierda - 8:.1f}" y="{y + 4:.1f}" '
            f'text-anchor="end">{escape(etiqueta)}</text>'
        )
    ancho_etiqueta = max(_ancho_texto(e) for e in equis) + 14
    cada = max(1, math.ceil(len(equis) * ancho_etiqueta / max(ancho, 1)))
    for i in range(len(equis) - 1, -1, -cada):
        piezas.append(
            f'<text x="{x_de(i):.1f}" y="{arriba + plano + 18}" text-anchor="middle">'
            f"{escape(equis[i])}</text>"
        )
    if limite:
        y = y_de(limite[1])
        piezas.append(
            f'<line x1="{izquierda:.1f}" x2="{izquierda + ancho:.1f}" y1="{y:.1f}" y2="{y:.1f}" '
            'stroke="var(--tenue)" stroke-width="1.5" stroke-dasharray="6 4"/>'
        )
    piezas.append(
        f'<line class="guia" y1="{arriba}" y2="{arriba + plano}" stroke="var(--eje)" '
        'style="opacity:0"/>'
    )
    finales: list[tuple[float, float, str]] = []
    for _, papel, valores in series:
        trazo, dentro = [], False
        for i, v in enumerate(valores):
            if not math.isfinite(v):
                dentro = False
                continue
            trazo.append(f"{'L' if dentro else 'M'}{x_de(i):.1f},{y_de(v):.1f}")
            dentro = True
        color = f"var(--s{COLOR[papel]})"
        piezas.append(
            f'<path d="{"".join(trazo)}" fill="none" stroke="{color}" stroke-width="2" '
            'stroke-linejoin="round" stroke-linecap="round"/>'
        )
        conocidos = [i for i, v in enumerate(valores) if math.isfinite(v)]
        for i in conocidos if len(conocidos) <= 12 else conocidos[-1:]:
            piezas.append(
                f'<circle cx="{x_de(i):.1f}" cy="{y_de(valores[i]):.1f}" r="4" fill="{color}" '
                'stroke="var(--fondo)" stroke-width="2"/>'
            )
        if conocidos:
            u = conocidos[-1]
            finales.append((x_de(u), y_de(valores[u]), formato(valores[u])))
    if limite:  # después de las series: el borde del texto las tapa y se puede leer
        piezas.append(
            f'<text class="sobre" x="{izquierda + 4:.1f}" y="{y_de(limite[1]) - 6:.1f}">'
            f"{escape(f'{limite[0]}: {formato(limite[1])}')}</text>"
        )
    alturas = sorted(y for _, y, _ in finales)
    if all(b - a >= 14 for a, b in zip(alturas, alturas[1:], strict=False)):
        piezas += [
            f'<text class="fuerte" x="{x + 9:.1f}" y="{y + 4:.1f}">{escape(t)}</text>'
            for x, y, t in finales
        ]
    leyenda = ""
    if len(series) > 1:
        leyenda = '<div class="leyenda">' + "".join(
            f'<span><i style="background:var(--s{COLOR[papel]})"></i>{escape(nombre)}</span>'
            for nombre, papel, _ in series
        )
        leyenda += "</div>"
    svg = (
        f'<svg class="grafico" viewBox="0 0 {_ANCHO} {alto}" role="img" tabindex="0" '
        f'aria-label="{escape(titulo, quote=True)}">{"".join(piezas)}</svg>'
    )

    def altura(i: int) -> float:
        valores = [vs[i] for _, _, vs in series if math.isfinite(vs[i])]
        return round(y_de(max(valores)), 1) if valores else arriba

    puntos = {
        "ancho": _ANCHO,
        "eje": "x",
        "x": list(equis),
        "px": [round(x_de(i), 1) for i in range(len(equis))],
        "py": [altura(i) for i in range(len(equis))],
        "series": [
            {
                "nombre": nombre,
                "color": COLOR[papel],
                "textos": [formato(v) if math.isfinite(v) else None for v in valores],
            }
            for nombre, papel, valores in series
        ],
    }
    filas = [
        [e, *(formato(vs[i]) if math.isfinite(vs[i]) else "—" for _, _, vs in series)]
        for i, e in enumerate(equis)
    ]
    if limite:
        filas.append([limite[0], formato(limite[1]), *[""] * (len(series) - 1)])
    tabla = tabla_html(
        [encabezado, *(n for n, _, _ in series)], filas, list(range(1, len(series) + 1))
    )
    return _figura(titulo, sub, leyenda, svg, puntos, tabla)


# --- página ---------------------------------------------------------------------------------

_ICONOS = {
    "bien": '<path d="M4 10.5l4 4 8-9" stroke="var(--bien)"/>',
    "aviso": '<path d="M10 3L18 17H2z M10 8v4 M10 14.4v.2" stroke="var(--aviso)"/>',
    "mal": '<path d="M5 5l10 10M15 5L5 15" stroke="var(--mal)"/>',
}


def estado(tipo: str, texto: str) -> str:
    """Etiqueta con icono y palabras: el color nunca va solo."""
    return (
        f'<span class="estado"><svg viewBox="0 0 20 20" fill="none" stroke-width="2.4" '
        f'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">{_ICONOS[tipo]}</svg>'
        f"{escape(texto)}</span>"
    )


def cifras(datos: Sequence[tuple[str, str, str]]) -> str:
    """Fila de números grandes: ``(nombre, valor, nota)``."""
    return (
        '<div class="cifras">'
        + "".join(
            f'<div class="cifra"><div class="nombre">{escape(n)}</div>'
            f'<div class="valor">{escape(v)}</div><div class="nota">{escape(nota)}</div></div>'
            for n, v, nota in datos
        )
        + "</div>"
    )


def lista(textos: Sequence[str]) -> str:
    return "<ul>" + "".join(f"<li>{escape(t)}</li>" for t in textos) + "</ul>" if textos else ""


def pagina(titulo: str, cuerpo: str) -> str:
    """Documento completo, listo para abrir con doble clic o adjuntar."""
    return (
        '<!DOCTYPE html>\n<html lang="es"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>{escape(titulo)}</title><style>{ESTILO}</style></head>"
        f"<body><main>{cuerpo}</main><script>{GUION}</script></body></html>\n"
    )
