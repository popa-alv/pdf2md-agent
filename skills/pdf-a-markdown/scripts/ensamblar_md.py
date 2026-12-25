#!/usr/bin/env python3
"""
Ensambla el Markdown final a partir del borrador y de las transcripciones de las páginas visuales.

Lee de la carpeta de trabajo:
  borrador.md      generado por preparar_pdf.py (se puede retocar con ediciones pequeñas)
  visuales*.md     transcripciones; cada página empieza con una línea  <!-- pág. N -->
                   Si el contenido de una página es solo  @texto  se conserva el texto extraído
                   convertido a Markdown (útil si la imagen era decorativa o la tabla ya es legible).
  encabezados.txt  opcional: líneas "## Título exacto" que fijan el nivel de cada encabezado

Uso: python ensamblar_md.py carpeta_trabajo salida.md
Sale con código 1 si quedan páginas REVISAR sin transcribir.
"""
import os
import re
import sys
import tempfile
import unicodedata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from preparar_pdf import a_markdown  # noqa: E402

BLOQUE = re.compile(r"<!-- REVISAR pág\. (\d+)([^\n]*?)-->\n(.*?)\n<!-- /REVISAR -->", re.S)
ENTRADA = re.compile(r"^<!--\s*p[áa]g\.\s*(\d+)\s*-->[ \t]*$", re.IGNORECASE)
ARCHIVO_VISUAL = re.compile(r"^visuales(?:-\d+)?\.md$", re.IGNORECASE)
APERTURA_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
ENCABEZADO = re.compile(r"^(#{1,6})\s+(.*)$")


def norm(s):
    return " ".join(s.split())


def _actualizar_fence(linea: str, cerca_actual):
    m = APERTURA_FENCE.match(linea)
    if not m:
        return cerca_actual
    marcador, resto = m.group(1), m.group(2)
    ch, largo = marcador[0], len(marcador)
    if cerca_actual is None:
        if ch == "`" and "`" in resto:
            return None
        return (ch, largo)
    ch_ab, largo_ab = cerca_actual
    if ch == ch_ab and largo >= largo_ab and not resto.strip():
        return None
    return cerca_actual


def _es_archivo_visual(ruta: Path) -> bool:
    return bool(ARCHIVO_VISUAL.fullmatch(ruta.name))


def _clave_natural(ruta: Path) -> tuple:
    nombre = ruta.name.casefold()
    es_principal = 1 if nombre == "visuales.md" else 0
    trozos = tuple(
        (0, int(t)) if t.isdigit() else (1, t)
        for t in re.split(r"(\d+)", nombre)
        if t
    )
    return (es_principal, trozos)


def _parsear_visuales_texto(texto: str):
    por_pagina = {}
    huerfanas = []
    pagina_actual = None
    buffer = []
    cerca = None

    def volcar():
        nonlocal buffer
        if pagina_actual is not None:
            por_pagina[pagina_actual] = "\n".join(buffer).strip()
        buffer = []

    for linea in texto.lstrip("\ufeff").splitlines():
        if cerca is None:
            m = ENTRADA.fullmatch(unicodedata.normalize("NFC", linea))
            if m:
                volcar()
                pagina_actual = int(m.group(1))
                continue
        cerca = _actualizar_fence(linea, cerca)
        if pagina_actual is None:
            huerfanas.append(linea)
        else:
            buffer.append(linea)
    volcar()
    return por_pagina, "\n".join(huerfanas).strip()


def leer_visuales(carpeta):
    carpeta = Path(carpeta)
    visuales = {}
    archivos = [f for f in carpeta.iterdir() if f.is_file() and _es_archivo_visual(f)]
    for f in sorted(archivos, key=_clave_natural):
        texto = f.read_text(encoding="utf-8-sig", errors="replace")
        entradas, huerfano = _parsear_visuales_texto(texto)
        if entradas and huerfano:
            print(f"AVISO: texto sin cabecera <!-- pág. N --> en {f.name}", file=sys.stderr)
        elif not entradas and texto.strip():
            print(f"AVISO: {f.name} no contiene cabeceras <!-- pág. N -->", file=sys.stderr)
        for p, cuerpo in entradas.items():
            if not cuerpo and visuales.get(p):
                print(
                    f"AVISO: entrada vacía para pág. {p} en {f.name} ignorada (conserva contenido previo)",
                    file=sys.stderr,
                )
                continue
            visuales[p] = cuerpo
    return visuales


def aplicar_encabezados(texto, f_enc):
    mapa = {}
    for l in f_enc.read_text(encoding="utf-8").splitlines():
        m = ENCABEZADO.match(l.strip())
        if m:
            mapa[norm(m.group(2))] = m.group(1)
    if not mapa:
        return texto
    out, en_codigo = [], False
    for l in texto.splitlines():
        if l.lstrip().startswith("```"):
            en_codigo = not en_codigo
        elif not en_codigo and not l.startswith((" ", "-", "|", ">", "<!--", "*")):
            m = ENCABEZADO.match(l)
            contenido = m.group(2) if m else l
            nivel = mapa.get(norm(contenido))
            if nivel and contenido.strip():
                l = f"{nivel} {contenido.strip()}"
        out.append(l)
    return "\n".join(out)


def main():
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    carpeta, salida = Path(sys.argv[1]), Path(sys.argv[2])
    borrador = (carpeta / "borrador.md").read_text(encoding="utf-8")
    visuales = leer_visuales(carpeta)
    pendientes = []

    def sustituir(m):
        p, meta, cuerpo = int(m.group(1)), m.group(2), m.group(3)
        v = visuales.get(p)
        if v is None:
            pendientes.append(p)
            return m.group(0)
        if v == "@texto":
            bruto = re.fullmatch(r"(`{4,})text\n(.*)\n\1", cuerpo, re.S)
            v = a_markdown(bruto.group(2) if bruto else cuerpo, titulo="diapo=1" in meta)
        return f"<!-- pág. {p} -->\n{v}"

    texto = BLOQUE.sub(sustituir, borrador)
    f_enc = carpeta / "encabezados.txt"
    if f_enc.exists():
        texto = aplicar_encabezados(texto, f_enc)
    texto = re.sub(r"\n{3,}", "\n\n", texto).strip() + "\n"
    salida.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="\n", dir=salida.parent, delete=False, suffix=".tmp"
        ) as f:
            f.write(texto)
            f.flush()
            tmp_path = Path(f.name)
        os.replace(tmp_path, salida)
    except Exception:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)
        raise

    sin_usar = sorted(set(visuales) - {int(m.group(1)) for m in BLOQUE.finditer(borrador)})
    print(f"Escrito: {salida}")
    if sin_usar:
        print(f"AVISO: transcripciones sin bloque REVISAR en el borrador (ignoradas): {sin_usar}")
    if pendientes:
        print(f"PENDIENTES: faltan las páginas {sorted(pendientes)} (añádelas a visuales.md y repite)")
        sys.exit(1)
    print("Sin páginas pendientes.")


if __name__ == "__main__":
    main()
