# -*- coding: utf-8 -*-
"""Extraccion de claves de examenes tipo test (recuadros amarillos)."""
from __future__ import annotations

from pathlib import Path

from .config import escribir_atomico

def es_amarillo(relleno) -> bool:
    """Recuadro de resaltado (amarillo puro) usado para marcar respuestas."""
    return bool(relleno) and relleno[0] > 0.9 and relleno[1] > 0.9 and relleno[2] < 0.25


def extraer_resaltados(pdf: Path) -> dict[int, list[str]]:
    """Texto marcado con recuadros amarillos, por pagina (1-based).

    Se hace a nivel de caracter para no arrastrar la linea entera cuando el
    resaltado cubre solo una de las cuatro opciones de una misma linea.
    """
    try:
        import pymupdf
    except Exception:  # noqa: BLE001
        return {}

    resultado: dict[int, list[str]] = {}
    try:
        documento = pymupdf.open(str(pdf))
    except Exception:  # noqa: BLE001
        return {}

    with documento:
        for numero, pagina in enumerate(documento, start=1):
            rects = [
                d["rect"]
                for d in pagina.get_drawings()
                if es_amarillo(d.get("fill")) and d["rect"].get_area() > 20
            ]
            if not rects:
                continue

            fragmentos: list[tuple[float, float, str]] = []
            bloques_texto = pagina.get_text("rawdict").get("blocks", [])
            for rect in rects:
                lineas: dict[int, list[tuple[float, str]]] = {}
                for bloque in bloques_texto:
                    for linea in bloque.get("lines", []):
                        clave_y = round(linea["bbox"][1])
                        for span in linea["spans"]:
                            for caracter in span["chars"]:
                                x0, y0, x1, y1 = caracter["bbox"]
                                centro_x, centro_y = (x0 + x1) / 2, (y0 + y1) / 2
                                if rect.x0 <= centro_x <= rect.x1 and rect.y0 <= centro_y <= rect.y1:
                                    lineas.setdefault(clave_y, []).append((x0, caracter["c"]))
                texto = " ".join(
                    "".join(c for _, c in sorted(piezas)).strip()
                    for _, piezas in sorted(lineas.items())
                ).strip()
                if texto:
                    fragmentos.append((rect.y0, rect.x0, texto))

            vistos: list[str] = []
            for _, _, texto in sorted(fragmentos):
                if texto not in vistos:
                    vistos.append(texto)
            if vistos:
                resultado[numero] = vistos

    return resultado


def seccion_clave(resaltados: dict[int, list[str]]) -> str:
    if not resaltados:
        return ""
    lineas = [
        "",
        "---",
        "",
        "## Clave de respuestas",
        "",
        "> Los recuadros amarillos del PDF original marcan la opcion correcta.",
        "",
    ]
    for pagina in sorted(resaltados):
        lineas.append(f"- **p. {pagina}**: {' · '.join(resaltados[pagina])}")
    lineas.append("")
    return "\n".join(lineas)


def escribir_visuales_texto(trabajo: Path, paginas: list[int]) -> Path:
    """Marca como `@texto` cada pagina REVISAR (conserva el texto extraido)."""
    partes: list[str] = []
    for numero in paginas:
        partes.append(f"<!-- pág. {numero} -->")
        partes.append("@texto")
        partes.append("")
    destino = trabajo / "visuales.md"
    escribir_atomico(destino, "\n".join(partes))
    return destino

