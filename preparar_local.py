#!/usr/bin/env python3
"""Prepara un PDF para consultarlo con cualquier asistente que lea archivos."""
from __future__ import annotations

import argparse
import io
import json
import os
import re
import sys
import tempfile
import unicodedata
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

MASCARA_OFFLINE = 0x00001000 | 0x00040000 | 0x00400000


def es_offline(ruta: Path) -> bool:
    """True si el archivo es un placeholder de OneDrive (sin descargar)."""
    try:
        atributos = os.lstat(ruta).st_file_attributes
    except (FileNotFoundError, NotADirectoryError, AttributeError):
        return False
    except OSError:
        return True
    return bool(atributos & MASCARA_OFFLINE)


MARCA_PAGINA = re.compile(r"<!--[ \t]*(REVISAR[ \t]+)?p[áa]g\.[ \t]*(\d+)[ \t]*(?:\|[^\n]*?)?-->[ \t]*")
BLOQUE_CODIGO = re.compile(r" {0,3}(`{3,}|~{3,})(.*)")
OPERADORES = "<=>±×÷≈≠≤≥"
TOKEN = re.compile(rf"[+-]?\d+(?:[.,]\d+)*|[^\W\d_]+|[{OPERADORES}]")
SEPARACION_COLUMNAS = re.compile(r"\S {4,}\S")
REFERENCIA = "> Consulta el original en la "
UMBRAL_TEXTO = 0.95


@dataclass
class Pagina:
    numero: int
    texto: str
    motivos: list[str]


def leer_pagina(pagina) -> Pagina:
    texto = pagina.extract_text() or ""
    motivos = []
    if pagina.images:
        # Una imagen pequeña también importa si es el único contenido legible.
        area = max(pagina.width * pagina.height, 1)
        if not texto.strip() or any(im['width'] * im['height'] >= area * 0.01 for im in pagina.images):
            motivos.append("imagen" if texto.strip() else "sin_capa_de_texto")

    formas = pagina.lines + pagina.rects + pagina.curves
    margen = pagina.height * 0.08
    if any(
        max(forma["width"], forma["height"]) >= 12
        and not (forma["height"] <= 2 and (forma["bottom"] < margen or forma["top"] > pagina.height - margen))
        for forma in formas
    ):
        motivos.append("trazos_vectoriales")

    if not motivos and texto.strip():
        lineas = texto.splitlines()
        if sum(bool(SEPARACION_COLUMNAS.search(linea)) for linea in lineas) >= 2:
            motivos.append("tabla_o_columnas")
        else:
            lineas_layout = (pagina.extract_text(layout=True) or "").splitlines()
            if sum(bool(SEPARACION_COLUMNAS.search(linea)) for linea in lineas_layout) >= 2:
                motivos.append("tabla_o_columnas")

    if re.search(r"\ufffd|\(cid:\d+\)", texto):
        motivos.append("caracteres_sin_decodificar")
    subtipos = (anotacion["data"].get("Subtype") for anotacion in pagina.annots)
    if any(getattr(subtipo, "name", subtipo) != "Link" for subtipo in subtipos):
        motivos.append("anotaciones")
    if not texto.strip() and not motivos:
        # Una página sin objetos reconocidos puede estar vacía o usar contenido
        # que el extractor no representa, por ejemplo un sombreado PDF.
        motivos.append("sin_texto_extraible")
    return Pagina(pagina.page_number, texto, motivos)


def separar_markdown(texto: str) -> tuple[dict[int, str], set[int], set[int]]:
    bloques, duplicadas, pendientes = {}, set(), set()
    pagina, cerca = None, ""
    for linea in texto.splitlines():
        bloque = BLOQUE_CODIGO.fullmatch(linea)
        if bloque:
            marcador, resto = bloque[1], bloque[2]
            if not cerca:
                if not (marcador[0] == "`" and "`" in resto):
                    cerca = marcador
            elif marcador[0] == cerca[0] and len(marcador) >= len(cerca) and not resto.strip():
                cerca = ""
        marca = MARCA_PAGINA.fullmatch(unicodedata.normalize("NFC", linea)) if not cerca else None
        if marca:
            pagina = int(marca[2])
            if pagina in bloques:
                duplicadas.add(pagina)
            bloques[pagina] = []
            if marca[1]:
                pendientes.add(pagina)
        elif pagina is not None:
            bloques[pagina].append(linea)
    if cerca and pagina is not None:
        pendientes.add(pagina)
    return {p: "\n".join(lineas) for p, lineas in bloques.items()}, duplicadas, pendientes


def tokens(texto: str) -> Counter[str]:
    texto = unicodedata.normalize("NFKC", texto).casefold().replace("−", "-")
    texto = texto.replace("<=", "≤").replace(">=", "≥").replace("!=", "≠")
    texto = re.sub(r"(?<=\d)([.,])[ \t]+(?=\d)", r"\1", texto)
    return Counter(TOKEN.findall(texto))


def cuerpo_markdown(texto: str) -> str:
    texto = "\n".join(linea for linea in texto.splitlines() if not linea.startswith(REFERENCIA))
    texto = re.sub(r"^ {0,3}>[ \t]", "", texto, flags=re.M)
    texto = re.sub(r"<!--.*?-->", "", texto, flags=re.S)
    texto = re.sub(r"!\[[^\]\n]*(?<!\\)\]\([^\n]*?\)", "", texto)
    return re.sub(r"(?<!\\)\]\([^\n]*?\)", "]", texto)


def evaluar_paginas(paginas: list[Pagina], markdown: str) -> tuple[list[dict], list[int]]:
    bloques, duplicadas, pendientes = separar_markdown(markdown)
    resultado = []
    for pagina in paginas:
        numero = pagina.numero
        motivos = list(pagina.motivos)
        cobertura, cifras, operadores = None, [], []
        if numero not in bloques:
            motivos.append("pagina_sin_marcador")
        elif numero in duplicadas:
            motivos.append("marcador_duplicado")
        else:
            cuerpo = cuerpo_markdown(bloques[numero])
            if numero in pendientes or re.search(r"\[ilegible\]|\bREVISAR\s+pág\.", cuerpo, re.I):
                motivos.append("transcripcion_pendiente_o_ilegible")
            referencia = tokens(pagina.texto)
            if referencia:
                ausentes = referencia - tokens(cuerpo)
                cobertura = 1 - ausentes.total() / referencia.total()
                cifras = [token for token in ausentes if token.lstrip("+-")[:1].isdigit()]
                operadores = [token for token in ausentes if token in OPERADORES]
                if cifras:
                    motivos.append("cifras_ausentes")
                if operadores:
                    motivos.append("operadores_ausentes")
                if cobertura < UMBRAL_TEXTO:
                    motivos.append("cobertura_textual_baja")
        resultado.append({
            "pagina": numero,
            "motivos": motivos,
            "cobertura_textual": round(cobertura, 4) if cobertura is not None else None,
            "cifras_ausentes": cifras,
            "operadores_ausentes": operadores,
        })
    extras = sorted(set(bloques) - {pagina.numero for pagina in paginas})
    return resultado, extras


def enlace(origen: Path, directorio: Path) -> str:
    try:
        relativo = os.path.relpath(origen, directorio)
    except ValueError:
        return origen.as_uri()  # Windows, entre unidades distintas.
    return quote(Path(relativo).as_posix(), safe="/")


def texto_literal(texto: str) -> str:
    """Evita que el texto del PDF se convierta en un enlace, comentario o bloque."""
    return re.sub(r"([\\`*_{}\[\]<>#|])", r"\\\1", texto)


def crear_markdown(paginas: list[Pagina], pdf: Path, salida: Path, revisar: set[int]) -> str:
    uri = enlace(pdf, salida.parent)
    partes = [f"# {texto_literal(pdf.stem)}"]
    for pagina in paginas:
        numero = pagina.numero
        partes.append(f"<!-- pág. {numero} -->")
        if numero in revisar:
            partes.append(f"{REFERENCIA}[página {numero}]({uri}#page={numero}).")
        if pagina.texto.strip():
            partes.append(texto_literal(pagina.texto.strip()))
    return "\n\n".join(partes) + "\n"


def guardar_nuevo(ruta: Path, datos: bytes) -> None:
    """Publica de forma atómica y admite una repetición idéntica."""
    ruta.parent.mkdir(parents=True, exist_ok=True)
    archivo = tempfile.NamedTemporaryFile(dir=ruta.parent, delete=False)
    temporal = Path(archivo.name)
    try:
        with archivo:
            archivo.write(datos)
        if os.name == "nt":
            temporal.rename(ruta)  # En Windows falla si el destino ya existe.
        else:
            os.link(temporal, ruta)
    except FileExistsError:
        if es_offline(ruta) or ruta.read_bytes() != datos:
            raise FileExistsError(f"El destino ya existe con otro contenido: {ruta}") from None
    finally:
        temporal.unlink(missing_ok=True)


def procesar(args: argparse.Namespace, abrir_pdf) -> dict:
    pdf = args.pdf.absolute()
    md = (args.salida or args.comprobar).absolute()
    if es_offline(pdf) or es_offline(md):
        raise ValueError("El PDF o el Markdown está sin descargar")
    if pdf.suffix.lower() != ".pdf" or not pdf.is_file():
        raise ValueError(f"Se esperaba un PDF existente: {pdf}")
    if md.suffix.lower() != ".md":
        raise ValueError(f"La ruta Markdown debe terminar en .md: {md}")

    with abrir_pdf(pdf) as documento:
        paginas = []
        for pagina in documento.pages:
            paginas.append(leer_pagina(pagina))
            pagina.close()  # Libera los objetos de análisis antes de pasar a la siguiente.
        if not paginas:
            raise ValueError("El PDF no tiene páginas")

        markdown = md.read_text(encoding="utf-8-sig") if args.comprobar else crear_markdown(paginas, pdf, md, set())
        evaluacion, extras = evaluar_paginas(paginas, markdown)
        revisar = {p["pagina"]: p for p in evaluacion if p["motivos"]}
        if args.salida:
            markdown = crear_markdown(paginas, pdf, md, set(revisar))
            guardar_nuevo(md, markdown.encode("utf-8"))

        for numero, detalle in revisar.items():
            detalle["referencia_pdf"] = f"{pdf.as_uri()}#page={numero}"
            if args.imagenes:
                # El nombre incluye el PDF para poder reunir varios documentos en una carpeta.
                base_img = args.imagenes.resolve()
                nombre_seguro = Path(pdf.stem).name
                ruta = (base_img / f"{nombre_seguro}-p{numero:03d}.png").resolve()
                if not ruta.is_relative_to(base_img):
                    raise ValueError(f"Ruta de imagen fuera de {base_img}: {ruta}")
                buffer = io.BytesIO()
                documento.pages[numero - 1].to_image(resolution=160).save(buffer, format="PNG", quantize=False)
                guardar_nuevo(ruta, buffer.getvalue())
                detalle["imagen"] = str(ruta)

    if len(revisar) * 2 >= len(paginas):
        estrategia = "pdf"
    elif revisar or extras:
        estrategia = "markdown_y_paginas"
    else:
        estrategia = "markdown"
    return {
        "pdf": str(pdf), "markdown": str(md), "estrategia": estrategia,
        "paginas": len(paginas), "paginas_a_consultar": list(revisar),
        "marcadores_fuera_de_rango": extras, "detalle": evaluacion,
        "caracteres_markdown": len(markdown),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdf", type=Path, help="PDF local")
    modo = parser.add_mutually_exclusive_group(required=True)
    modo.add_argument("--salida", type=Path, help="ruta de un Markdown nuevo")
    modo.add_argument("--comprobar", type=Path, help="Markdown existente con marcas de página")
    parser.add_argument("--imagenes", type=Path, help="carpeta para exportar las páginas a consultar como PNG")
    parser.add_argument("--json", action="store_true", help="informe estructurado en stdout")
    args = parser.parse_args(argv)

    try:
        import pdfplumber
        from pdfplumber.utils.exceptions import PdfminerException
    except ImportError as error:
        print(f"El modo local necesita pdfplumber y sus dependencias: {error}", file=sys.stderr)
        return 2
    try:
        resultado = procesar(args, pdfplumber.open)
    except (OSError, ValueError, RuntimeError, PdfminerException) as error:
        print(f"Error: {error or type(error).__name__}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(resultado, ensure_ascii=False, indent=2))
    else:
        print(f"{resultado['estrategia']} · {resultado['paginas']} páginas · {resultado['markdown']}")
        for pagina in resultado["detalle"]:
            if pagina["motivos"]:
                print(f"Pág. {pagina['pagina']}: {', '.join(pagina['motivos'])}")
        if resultado["marcadores_fuera_de_rango"]:
            print("Marcadores fuera de rango:", resultado["marcadores_fuera_de_rango"])
    return int(bool(args.comprobar and resultado["estrategia"] != "markdown"))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    raise SystemExit(main())
