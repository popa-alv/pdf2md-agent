# -*- coding: utf-8 -*-
"""Fichas ligeras Markdown de referencia para PDFs eminentemente visuales."""
from __future__ import annotations

import re
from pathlib import Path

from .auditoria import ResultadoSync, carpeta_de
from .config import (
    MOTIVO_REFERENCIA_DEFECTO,
    compilar_patron,
    es_offline,
    escribir_atomico,
    resolver_hook,
    sondear_pdf,
)

def _escapar_yaml(texto: str) -> str:
    return (
        texto.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\r", "\\r")
        .replace("\n", "\\n")
        .replace("\t", "\\t")
    )


def _neutralizar_comentarios_html(texto: str) -> str:
    return texto.replace("<!--", "&lt;!--")


def extraer_indice_pdf(pdf: Path) -> tuple[int | None, int | None, list[tuple[int, str]], str]:
    """Devuelve (paginas, total_imagenes, [(num_pag, resumen)], error) sin modificar el PDF."""
    try:
        import pymupdf as fitz
    except Exception:  # noqa: BLE001
        try:
            import fitz
        except Exception:  # noqa: BLE001
            fitz = None

    if fitz is None:
        paginas, cifrado, error = sondear_pdf(pdf)
        if cifrado:
            return None, None, [], "PDF cifrado"
        return paginas, None, [], error

    try:
        with fitz.open(str(pdf)) as doc:
            if getattr(doc, "needs_pass", False):
                return None, None, [], "PDF cifrado"
            total_imagenes = 0
            indice: list[tuple[int, str]] = []
            for num_pag, page in enumerate(doc, start=1):
                total_imagenes += len(page.get_images())
                lineas = [
                    re.sub(r"\s+", " ", ln).strip()
                    for ln in page.get_text("text").splitlines()
                ]
                lineas = [ln for ln in lineas if ln]
                if not lineas:
                    indice.append((num_pag, "(contenido visual sin texto)"))
                    continue
                resumen = " — ".join(lineas[:2])
                if len(resumen) > 140:
                    resumen = resumen[:137].rstrip() + "..."
                indice.append((num_pag, resumen))
            return int(doc.page_count), total_imagenes, indice, ""
    except Exception as exc:  # noqa: BLE001
        return None, None, [], f"{type(exc).__name__}: {exc}"[:200]


def construir_ficha_referencia(
    pdf: Path,
    motivo: str,
    paginas: int | None,
    imagenes: int | None,
    indice: list[tuple[int, str]],
) -> str:
    """Construye una ficha Markdown ligera de referencia para agentes locales."""
    motivo_limpio = _neutralizar_comentarios_html((motivo or MOTIVO_REFERENCIA_DEFECTO).strip())
    lineas = [
        "---",
        "tipo: referencia_pdf",
        f'pdf_original: "{_escapar_yaml("../" + pdf.name)}"',
    ]
    if paginas is not None:
        lineas.append(f"paginas: {paginas}")
    if imagenes is not None:
        lineas.append(f"imagenes: {imagenes}")
    lineas.extend([
        f'motivo: "{_escapar_yaml(motivo_limpio)}"',
        "---",
        "",
        f"# {pdf.stem}",
        "",
        "> **Ficha de referencia (no transcrito a texto completo).**",
        f"> Motivo: {motivo_limpio}.",
        f"> **Para agentes locales:** si necesitas inspeccionar los diagramas, tablas o gráficos exactos, abre el PDF original en `../{pdf.name}`.",
    ])
    if indice:
        lineas.extend(["", "## Índice orientativo por página", ""])
        for num_pag, resumen in indice:
            lineas.append(f"- **Pág. {num_pag}:** {_neutralizar_comentarios_html(resumen)}")
    lineas.append("")
    return "\n".join(lineas)


def crear_ficha_referencia(
    pdf: Path,
    config: dict,
    motivo: str = "",
    seco: bool = False,
) -> ResultadoSync:
    """Genera una ficha .md ligera en la carpeta Markdown del PDF (respetando OFFLINE y .bak)."""
    if not pdf.is_file() or pdf.suffix.lower() != ".pdf":
        return ResultadoSync(pdf, pdf, "ERROR", nota="no es un PDF existente")

    patron = compilar_patron(config["carpeta_markdown"])
    markdown, nueva = carpeta_de(pdf, patron, config)
    destino = markdown / f"{pdf.stem}.md"

    if resolver_hook("es_offline", es_offline)(pdf):
        return ResultadoSync(pdf, destino, "BLOQUEADO", nota="offline (placeholder de OneDrive)")

    if seco:
        nota = f"creara {markdown.name} (ficha)" if nueva else "simulacion (ficha)"
        return ResultadoSync(pdf, destino, "PENDIENTE", nota=nota)

    paginas, imagenes, indice, error = resolver_hook("extraer_indice_pdf", extraer_indice_pdf)(pdf)
    if error:
        return ResultadoSync(pdf, destino, "ERROR", nota=error)

    contenido = construir_ficha_referencia(
        pdf,
        motivo or MOTIVO_REFERENCIA_DEFECTO,
        paginas,
        imagenes,
        indice,
    )

    try:
        escribir_atomico(
            destino,
            contenido,
            bak=bool(config.get("conversion", {}).get("sobrescribir_con_bak", True)),
        )
    except Exception as exc:  # noqa: BLE001
        return ResultadoSync(pdf, destino, "ERROR", nota=f"{type(exc).__name__}: {exc}"[:200])

    nota = "ficha de referencia"
    if paginas is not None:
        nota += f" ({paginas} pags"
        if imagenes is not None:
            nota += f", {imagenes} imgs"
        nota += ")"
    return ResultadoSync(pdf, destino, "CONVERTIDO", nota=nota)

