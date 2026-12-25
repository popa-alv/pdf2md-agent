# -*- coding: utf-8 -*-
"""Parseo de visuales*.md y lint determinista de Mermaid, tablas y marcadores."""
from __future__ import annotations

import re
import sys
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

from .config import MARCADOR_REVISAR, RE_PAGINA_REVISAR

RE_ENTRADA_VISUAL = re.compile(r"^<!--\s*p[áa]g\.\s*(\d+)\s*-->[ \t]*$", re.IGNORECASE)
RE_ARCHIVO_VISUAL = re.compile(r"^visuales(?:-\d+)?\.md$", re.IGNORECASE)
RE_APERTURA_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")


def _actualizar_fence(linea: str, cerca_actual: tuple[str, int] | None) -> tuple[str, int] | None:
    """Actualiza el estado de bloque cercado CommonMark (caracter y longitud)."""
    m = RE_APERTURA_FENCE.match(linea)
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


def clave_natural_nombre(nombre: str) -> tuple:
    """Clave de orden natural con tuplas tipadas (visuales-2.md antes que visuales-10.md)."""
    nombre_low = nombre.casefold()
    es_principal = 1 if nombre_low == "visuales.md" else 0
    trozos = tuple(
        (0, int(t)) if t.isdigit() else (1, t)
        for t in re.split(r"(\d+)", nombre_low)
        if t
    )
    return (es_principal, trozos)


def archivos_visuales(trabajo: Path) -> list[Path]:
    """Devuelve visuales-N.md en orden natural y luego visuales.md."""
    if not trabajo or not trabajo.is_dir():
        return []
    candidatos = [
        p for p in trabajo.iterdir()
        if p.is_file() and RE_ARCHIVO_VISUAL.fullmatch(p.name)
    ]
    candidatos.sort(key=lambda p: clave_natural_nombre(p.name))
    return candidatos


def parsear_visuales_texto(texto: str) -> tuple[dict[int, str], str]:
    """Parsea entradas <!-- pág. N --> respetando fences y NFD/pag. sin tilde.

    Devuelve (por_pagina, huerfano_previo).
    """
    por_pagina: dict[int, str] = {}
    huerfanas: list[str] = []
    pagina_actual: int | None = None
    buffer: list[str] = []
    cerca: tuple[str, int] | None = None

    def volcar() -> None:
        nonlocal buffer
        if pagina_actual is not None:
            por_pagina[pagina_actual] = "\n".join(buffer).strip()
        buffer = []

    for linea in texto.lstrip("\ufeff").splitlines():
        if cerca is None:
            normalizada = unicodedata.normalize("NFC", linea)
            m = RE_ENTRADA_VISUAL.fullmatch(normalizada)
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


def leer_visuales_trabajo(trabajo: Path) -> str:
    """Fusiona en memoria visuales-*.md y visuales.md usando utf-8-sig y orden natural."""
    archivos = archivos_visuales(trabajo)
    if not archivos:
        return ""
    por_pagina: dict[int, str] = {}
    sin_cabecera: list[str] = []
    for f in archivos:
        texto = f.read_text(encoding="utf-8-sig", errors="replace")
        entradas, huerfano = parsear_visuales_texto(texto)
        if entradas:
            if huerfano:
                print(f"AVISO: texto sin cabecera <!-- pág. N --> en {f.name}", file=sys.stderr)
            for pag, cuerpo in entradas.items():
                if not cuerpo and por_pagina.get(pag):
                    print(
                        f"AVISO: entrada vacia para pág. {pag} en {f.name} ignorada (conserva contenido previo)",
                        file=sys.stderr,
                    )
                    continue
                por_pagina[pag] = cuerpo
        elif texto.strip():
            print(f"AVISO: {f.name} no contiene cabeceras <!-- pág. N -->", file=sys.stderr)
            sin_cabecera.append(texto.strip())
    if por_pagina:
        bloques = [f"<!-- pág. {p} -->\n{por_pagina[p]}" for p in sorted(por_pagina)]
        return "\n\n".join(bloques) + "\n"
    return "\n\n".join(sin_cabecera) + ("\n" if sin_cabecera else "")


@dataclass
class LintResultado:
    errores: list[str] = field(default_factory=list)
    avisos: list[str] = field(default_factory=list)

    @property
    def es_valido(self) -> bool:
        return len(self.errores) == 0


VALID_MERMAID_TYPES = {
    "flowchart", "graph", "sequencediagram", "classdiagram",
    "statediagram", "statediagram-v2", "erdiagram", "journey",
    "gantt", "pie", "gitgraph", "mindmap", "quadrantchart",
    "xychart", "xychart-beta", "block-beta", "timeline", "zenuml",
    "sankey-beta", "packet-beta", "architecture-beta", "treemap-beta",
    "kanban", "radar-beta",
}
MERMAID_NODE_TYPES = {"flowchart", "graph", "statediagram", "statediagram-v2"}


def _quitar_comentario_mermaid(linea: str) -> str:
    """Elimina %% solo fuera de comillas dobles."""
    en_comillas = False
    i = 0
    while i < len(linea):
        ch = linea[i]
        if ch == "\\" and en_comillas:
            i += 2
            continue
        if ch == '"':
            en_comillas = not en_comillas
        elif not en_comillas and ch == "%" and i + 1 < len(linea) and linea[i + 1] == "%":
            return linea[:i]
        i += 1
    return linea


def comprobar_etiquetas_nodo(linea: str) -> list[str]:
    """Comprueba que nodos mermaid con ()[]{} esten entrecomillados."""
    errores = []
    linea = _quitar_comentario_mermaid(linea)

    # Delimitadores dobles validos en Mermaid: ([, [(, ((, [[, {{
    patrones_dobles = [
        (r'\b[A-Za-z0-9_-]+\s*\(\[\s*(.*?)\s*\]\)', "(){}"),
        (r'\b[A-Za-z0-9_-]+\s*\[\(\s*(.*?)\s*\)\]', "(){}"),
        (r'\b[A-Za-z0-9_-]+\s*\(\(\s*(.*?)\s*\)\)', "[]{}"),
        (r'\b[A-Za-z0-9_-]+\s*\[\[\s*(.*?)\s*\]\]', "(){}"),
        (r'\b[A-Za-z0-9_-]+\s*\{\{\s*(.*?)\s*\}\}', "()[]"),
    ]

    reemplazados = linea
    for pat, conflictivos in patrones_dobles:
        for m in re.finditer(pat, linea):
            content = m.group(1).strip()
            nodo_completo = m.group(0)
            es_entrecomillado = content.startswith('"') and content.endswith('"')
            if not es_entrecomillado and any(c in content for c in conflictivos):
                errores.append(f"Mermaid: etiqueta con ()/{{}} sin comillas en nodo: {nodo_completo}")
            reemplazados = reemplazados.replace(nodo_completo, "__NODO__")

    # Delimitadores simples: [, (, {
    # 1. Nodos entrecomillados seguros: ID["..."], ID("..."), ID{"..."}
    reemplazados = re.sub(r'\b[A-Za-z0-9_-]+\s*\[\s*"[^"\\]*(?:\\.[^"\\]*)*"\s*\]', '__NODO__', reemplazados)
    reemplazados = re.sub(r'\b[A-Za-z0-9_-]+\s*\(\s*"[^"\\]*(?:\\.[^"\\]*)*"\s*\)', '__NODO__', reemplazados)
    reemplazados = re.sub(r'\b[A-Za-z0-9_-]+\s*\{\s*"[^"\\]*(?:\\.[^"\\]*)*"\s*\}', '__NODO__', reemplazados)

    # 2. Nodos sin comillas
    for m in re.finditer(r'\b[A-Za-z0-9_-]+\s*\[([^\]]+)\]', reemplazados):
        content = m.group(1).strip()
        if any(c in content for c in "(){}"):
            errores.append(f"Mermaid: etiqueta con ()/{{}} sin comillas en nodo: {m.group(0)}")
    for m in re.finditer(r'\b[A-Za-z0-9_-]+\s*\(([^\)]+)\)', reemplazados):
        content = m.group(1).strip()
        if any(c in content for c in "[]{}"):
            errores.append(f"Mermaid: etiqueta con []/{{}} sin comillas en nodo: {m.group(0)}")
    for m in re.finditer(r'\b[A-Za-z0-9_-]+\s*\{([^\}]+)\}', reemplazados):
        content = m.group(1).strip()
        if any(c in content for c in "()[]"):
            errores.append(f"Mermaid: etiqueta con ()/[] sin comillas en nodo: {m.group(0)}")
    return errores


def extraer_columnas_fila(fila: str) -> list[str]:
    """Divide una fila Markdown en celdas ignorando | escapados, en codigo o en $...$."""
    f = fila.strip()
    if f.startswith("|"):
        f = f[1:]
    if f.endswith("|"):
        # Contar backslashes consecutivos antes del | final: par => separador real
        bs = 0
        j = len(f) - 2
        while j >= 0 and f[j] == "\\":
            bs += 1
            j -= 1
        if bs % 2 == 0:
            f = f[:-1]

    cols: list[str] = []
    actual: list[str] = []
    en_ticks = 0
    en_math = False
    i = 0
    n = len(f)
    while i < n:
        ch = f[i]
        if ch == "\\" and i + 1 < n and en_ticks == 0:
            actual.append(ch)
            actual.append(f[i + 1])
            i += 2
            continue
        if ch == "`" and not en_math:
            k = i
            while k < n and f[k] == "`":
                k += 1
            largo = k - i
            if en_ticks == 0:
                en_ticks = largo
            elif en_ticks == largo:
                en_ticks = 0
            actual.append(f[i:k])
            i = k
            continue
        if ch == "$" and en_ticks == 0:
            en_math = not en_math
            actual.append(ch)
            i += 1
            continue
        if ch == "|" and en_ticks == 0 and not en_math:
            cols.append("".join(actual).strip())
            actual = []
            i += 1
            continue
        actual.append(ch)
        i += 1
    cols.append("".join(actual).strip())
    return cols


def comprobar_tablas(md_texto: str) -> list[str]:
    """Comprueba que todas las filas de una tabla Markdown tengan el mismo numero de columnas."""
    errores = []
    lineas = md_texto.splitlines()
    i = 0
    cerca: tuple[str, int] | None = None
    while i < len(lineas):
        raw = lineas[i]
        nueva_cerca = _actualizar_fence(raw, cerca)
        if nueva_cerca != cerca or cerca is not None:
            cerca = nueva_cerca
            i += 1
            continue

        linea = raw.strip()
        if ("|" in linea) and (i + 1 < len(lineas)):
            siguiente = lineas[i + 1].strip()
            if re.match(r"^\|?(\s*:?-+:?\s*\|)+\s*:?-+:?\s*\|?$", siguiente):
                cols_cabecera = extraer_columnas_fila(linea)
                num_cols = len(cols_cabecera)
                cols_sep = extraer_columnas_fila(siguiente)
                if len(cols_sep) != num_cols:
                    errores.append(f"Tabla: separador con {len(cols_sep)} columnas, se esperaban {num_cols}")
                i += 2
                while i < len(lineas):
                    if _actualizar_fence(lineas[i], None) is not None:
                        break
                    fila = lineas[i].strip()
                    if not fila or "|" not in fila:
                        break
                    cols_fila = extraer_columnas_fila(fila)
                    if len(cols_fila) != num_cols:
                        errores.append(f"Tabla: fila con {len(cols_fila)} columnas, se esperaban {num_cols}: {fila}")
                    i += 1
                continue
        i += 1
    return errores


def lint_markdown(
    final_md: str,
    revisar_paginas: list[int] | None = None,
    visuales_texto: str | None = None,
    texto_extraido_por_pagina: dict[int, str] | None = None,
) -> LintResultado:
    """Verifica reglas sintacticas de mermaid, tablas y consistencia visual."""
    errores: list[str] = []
    avisos: list[str] = []

    # 1. Recorrido unico consciente de bloques cercados: mermaid, @texto y <!-- REVISAR
    lineas_fuera_codigo: list[str] = []
    cerca: tuple[str, int] | None = None
    en_mermaid = False
    mermaid_buf: list[str] = []

    def validar_mermaid(buf: list[str]) -> None:
        primera_linea = ""
        for ln in buf:
            s = ln.strip()
            if s and not s.startswith("%%"):
                primera_linea = s
                break
        tipo = primera_linea.split()[0].lower() if primera_linea else ""
        if tipo not in VALID_MERMAID_TYPES:
            errores.append(f"Mermaid: tipo de diagrama no valido o ausente: '{primera_linea}'")

        revisar_nodos = tipo in MERMAID_NODE_TYPES
        for ln in buf:
            s = ln.strip()
            if not s or s.startswith("%%"):
                continue
            sin_comm = _quitar_comentario_mermaid(ln)
            sin_escapes = sin_comm.replace(r'\"', '')
            if sin_escapes.count('"') % 2 != 0:
                errores.append(f"Mermaid: comillas dobles desparejadas en: {s}")
            if revisar_nodos:
                errores.extend(comprobar_etiquetas_nodo(ln))

    for linea in final_md.splitlines():
        if cerca is None:
            m_open = RE_APERTURA_FENCE.match(linea)
            if m_open:
                marcador, resto = m_open.group(1), m_open.group(2)
                if not (marcador[0] == "`" and "`" in resto):
                    cerca = (marcador[0], len(marcador))
                    en_mermaid = resto.strip().split()[0].lower() == "mermaid" if resto.strip() else False
                    mermaid_buf = []
                    continue
            lineas_fuera_codigo.append(linea)
        else:
            nueva = _actualizar_fence(linea, cerca)
            if nueva is None:
                if en_mermaid:
                    validar_mermaid(mermaid_buf)
                    en_mermaid = False
                    mermaid_buf = []
                cerca = None
            elif en_mermaid:
                mermaid_buf.append(linea)

    if cerca is not None and en_mermaid:
        errores.append("Mermaid: bloque sin cerrar")

    texto_fuera_codigo = "\n".join(lineas_fuera_codigo)

    # 2. Tablas
    errores.extend(comprobar_tablas(final_md))

    # 3. Marcador @texto literal sin resolver (fuera de bloques de codigo)
    if re.search(r"(?<!\S)@texto(?!\S)", texto_fuera_codigo):
        errores.append("Marcador '@texto' literal sin sustituir en el documento")

    # 4. Bloques <!-- REVISAR residuales (fuera de bloques de codigo)
    revisar_residual = sorted({int(m.group(1)) for m in RE_PAGINA_REVISAR.finditer(texto_fuera_codigo)})
    if revisar_residual:
        errores.append(f"Bloque REVISAR sin transcribir en el documento final (páginas: {revisar_residual})")
    elif MARCADOR_REVISAR.search(texto_fuera_codigo):
        errores.append("Bloque REVISAR sin transcribir en el documento final")

    # 5. Paginas de revisar.md sin entrada en visuales.md
    entradas_vis: dict[int, str] = {}
    if visuales_texto is not None:
        entradas_vis, _ = parsear_visuales_texto(visuales_texto)
    if revisar_paginas and visuales_texto is not None:
        for p in revisar_paginas:
            if p not in entradas_vis:
                errores.append(f"Página {p} de revisar.md sin entrada en visuales.md")

    # 6. Avisos
    n_ilegible = len(re.findall(r"\[ilegible\]", final_md, re.IGNORECASE))
    if n_ilegible > 0:
        avisos.append(f"{n_ilegible} marca(s) [ilegible] encontradas")

    if revisar_paginas and visuales_texto and texto_extraido_por_pagina:
        for p in revisar_paginas:
            bloque_vis = entradas_vis.get(p)
            if bloque_vis is not None and "@texto" not in bloque_vis:
                palabras_vis = len(bloque_vis.split())
                texto_ext = texto_extraido_por_pagina.get(p, "")
                palabras_ext = len(texto_ext.split())
                if palabras_ext >= 20 and palabras_vis < 0.5 * palabras_ext:
                    avisos.append(
                        f"Pág. {p}: transcripción con pocas palabras ({palabras_vis} vs {palabras_ext}), posible resumen"
                    )

    return LintResultado(errores=errores, avisos=avisos)

