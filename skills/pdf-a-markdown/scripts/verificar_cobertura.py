#!/usr/bin/env python3
"""
Comprueba que el Markdown recoge el texto del PDF.

Compara palabras y números de la capa de texto del PDF con los del .md, ignorando
tildes, mayúsculas y abreviaturas habituales (Vta., Cta., Tot., uds). Lista lo que falta
(los números son lo más grave) e indica en qué páginas del PDF aparece cada uno.
También falla si quedan bloques REVISAR sin transcribir o bloques de código sin cerrar.
No sustituye la revisión visual.

Uso: python verificar_cobertura.py documento.pdf salida.md [--trabajo CARPETA] [--umbral 95]
Con --trabajo usa el texto ya extraído (incluye el OCR), descarta las cabeceras y pies omitidos
a propósito del borrador y localiza las páginas; sin él ejecuta pdftotext.
Códigos de salida: 0 correcto, 1 hay problemas, 2 no se puede verificar (PDF sin texto).
"""
import argparse, json, re, subprocess, sys, unicodedata
from collections import Counter, defaultdict
from pathlib import Path

TOKEN = re.compile(r"\d+(?:[.,]\d+)*|[^\W\d_]+")
ABREVIATURAS = {
    "vta": "venta",
    "vtas": "ventas",
    "tot": "totales",
    "cta": "cuenta",
    "uds": "unidades",
    "ud": "unidad",
    "pag": "pagina",
    "pags": "paginas",
}
# Algunos PDF (Word justificado) parten los decimales en la capa de texto: "46.974, 40".
# Sin unirlos, el número cuenta como ausente aunque el .md lo recoja bien.
DECIMAL_ROTO = re.compile(r"(?<=\d)[.,][ \t]+(?=\d)")
DECIMAL_LATEX = re.compile(r"(?<=\d)\{,\}(?=\d)")
COMENTARIO_HTML = re.compile(r"<!--.*?-->", re.S)
ENLACE_MD = re.compile(r"(!?\[[^\]\n]*\])\([^\n)]*\)")
URL_CRUDA = re.compile(r"https?://\S+", re.I)
DELIM_FENCE = re.compile(r"^\s*(?:`{3,}|~{3,})[^\n]*$", re.M)


def limpiar_markdown(texto: str) -> str:
    """Elimina comentarios HTML, URLs y delimitadores de bloque antes de tokenizar."""
    texto = COMENTARIO_HTML.sub(" ", texto)
    texto = ENLACE_MD.sub(r"\1", texto)
    texto = URL_CRUDA.sub(" ", texto)
    texto = DELIM_FENCE.sub(" ", texto)
    return texto


def tokens(texto):
    texto = DECIMAL_LATEX.sub(",", texto)
    texto = DECIMAL_ROTO.sub(lambda m: m.group(0)[0], texto)
    # NFKC resuelve ligaduras (fi/fl/ff) incluso sin pasar por preparar_pdf.py.
    t = unicodedata.normalize("NFKC", texto).lower()
    t = unicodedata.normalize("NFD", t)
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")  # quita tildes
    return [ABREVIATURAS.get(x, x) for x in TOKEN.findall(t) if len(x) > 1 or x.isdigit()]


def fences_sin_cerrar(texto):
    abierto = None
    for l in texto.splitlines():
        m = re.match(r"^\s*(`{3,}|~{3,})(.*)$", l)
        if not m:
            continue
        marcador, resto = m.group(1), m.group(2)
        ch, largo = marcador[0], len(marcador)
        if abierto is None:
            if ch == "`" and "`" in resto:
                continue
            abierto = (ch, largo)
        elif ch == abierto[0] and largo >= abierto[1] and not resto.strip():
            abierto = None
    return abierto is not None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("pdf")
    ap.add_argument("md")
    ap.add_argument("--trabajo", help="carpeta de trabajo creada por preparar_pdf.py")
    ap.add_argument("--umbral", type=float, default=95.0)
    ap.add_argument("--max", type=int, default=40, help="máximo de palabras ausentes a mostrar")
    ap.add_argument("--json", action="store_true", help="salida estructurada en JSON")
    args = ap.parse_args()

    md = Path(args.md).read_text(encoding="utf-8", errors="replace")
    trabajo = Path(args.trabajo) if args.trabajo else None
    f_texto = trabajo / "texto_completo.txt" if trabajo else None
    if f_texto and f_texto.exists():
        texto_pdf = f_texto.read_text(encoding="utf-8", errors="replace")
    else:
        texto_pdf = subprocess.run(
            ["pdftotext", "-raw", args.pdf, "-"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
            check=True,
        ).stdout
    paginas = texto_pdf.split("\f")
    pdf_c = Counter(tokens(texto_pdf))

    f_plantilla = trabajo / "plantilla.txt" if trabajo else None
    if f_plantilla and f_plantilla.exists():  # líneas omitidas a propósito (cabeceras, pies, nº de página)
        for t, c in Counter(tokens(f_plantilla.read_text(encoding="utf-8", errors="replace"))).items():
            if t in pdf_c:
                pdf_c[t] -= c
                if pdf_c[t] <= 0:
                    del pdf_c[t]

    total = sum(pdf_c.values())
    problemas = False
    revisar = sorted({int(x) for x in re.findall(r"<!-- REVISAR pág\. (\d+)", md)})
    if revisar:
        problemas = True
    fences_abiertos = fences_sin_cerrar(md)
    if fences_abiertos:
        problemas = True
    if total == 0:
        if args.json:
            print(json.dumps({
                "estado": "sin_texto",
                "cobertura": None,
                "total": 0,
                "cubiertas": 0,
                "numeros_ausentes": [],
                "palabras_ausentes": [],
                "revisar": revisar,
                "fences_sin_cerrar": fences_abiertos,
                "donde": {},
            }, ensure_ascii=False))
        else:
            if revisar:
                print(f"ATENCIÓN, bloques REVISAR sin transcribir en las páginas: {revisar}")
            if fences_abiertos:
                print("ATENCIÓN, hay un bloque de código (``` ) sin cerrar en el .md")
            print("El PDF no tiene capa de texto ni OCR: no se puede verificar la cobertura. Revisa el render.")
        sys.exit(2)

    md_c = Counter(tokens(limpiar_markdown(md)))
    ausentes = pdf_c - md_c
    total_ausentes = sum(ausentes.values())
    cubiertas = total - total_ausentes
    cobertura = 100.0 * cubiertas / total
    numeros = sorted(t for t in ausentes if t[0].isdigit())
    if numeros or cobertura < args.umbral:
        problemas = True

    orden = [t for t, _ in ausentes.most_common(args.max)]
    buscar = set(numeros) | set(orden)
    donde = defaultdict(list)
    if buscar:  # en qué páginas aparece cada ausente
        for i, pag in enumerate(paginas, 1):
            presentes = set(tokens(pag))
            for t in buscar & presentes:
                donde[t].append(i)

    if args.json:
        print(json.dumps({
            "estado": "problemas" if problemas else "ok",
            "cobertura": round(cobertura, 1),
            "total": total,
            "cubiertas": cubiertas,
            "numeros_ausentes": numeros,
            "palabras_ausentes": orden,
            "revisar": revisar,
            "fences_sin_cerrar": fences_abiertos,
            "donde": {k: v[:5] for k, v in donde.items()},
        }, ensure_ascii=False))
        sys.exit(1 if problemas else 0)

    if revisar:
        print(f"ATENCIÓN, bloques REVISAR sin transcribir en las páginas: {revisar}")
    if fences_abiertos:
        print("ATENCIÓN, hay un bloque de código (``` ) sin cerrar en el .md")
    print(f"Cobertura: {cobertura:.1f} % ({cubiertas}/{total} palabras)")
    if numeros:
        print(f"ATENCIÓN, números del PDF ausentes: {numeros}")
    if buscar:
        if numeros:
            print("  Dónde están: " + "; ".join(f"{t} → pág. {', '.join(map(str, donde[t][:5]))}" for t in numeros if donde[t]))
        if orden:
            print("Ausentes (revisar; pueden ser paráfrasis o etiquetas de diagramas):")
            print(", ".join(orden))
            pags = Counter(p for t in orden for p in donde[t][:3])
            if pags:
                print("  Páginas con más ausentes: " + ", ".join(str(p) for p, _ in pags.most_common(8)))
    sys.exit(1 if problemas else 0)


if __name__ == "__main__":
    main()
