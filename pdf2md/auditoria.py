# -*- coding: utf-8 -*-
"""Descubrimiento de carpetas Markdown AI/IA, auditoria, cola y presentacion."""
from __future__ import annotations

import os
import re
import sys
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from .config import (
    AQUI,
    COLABLE,
    ORDEN_ESTADOS,
    RE_PAGINA_REVISAR,
    TITULO_ESTADO,
    compilar_patron,
    es_offline,
    escribir_atomico,
    expandir,
    ignorado,
    leer_marcador,
    normalizar,
    resolver_hook,
    sin_acentos,
    sondear_pdf,
)

@dataclass
class PdfEstado:
    ruta: Path
    estado: str
    paginas: int | None = None
    cifrado: bool = False
    nota: str = ""

    @property
    def nombre(self) -> str:
        return self.ruta.name


@dataclass
@dataclass
class Carpeta:
    padre: Path
    markdown: Path
    grafia: str
    pdfs: list[PdfEstado] = field(default_factory=list)
    mds: list[Path] = field(default_factory=list)
    huerfanos: list[Path] = field(default_factory=list)
    ambiguas: list[str] = field(default_factory=list)
    # La carpeta Markdown aun no existe: solo se crea si el usuario la pide.
    nueva: bool = False

    def contar(self, *estados: str) -> int:
        return sum(1 for p in self.pdfs if p.estado in estados)

    @property
    def faltan(self) -> int:
        return self.contar("FALTA", "OFFLINE", "SIN_CARPETA")

    @property
    def paginas_pendientes(self) -> int:
        return sum(p.paginas or 0 for p in self.pdfs if p.estado != "OK")


@dataclass
@dataclass
class Resultado:
    raiz: Path
    carpetas: list[Carpeta]
    sin_activar: int
    sin_paginas: bool = False

    @property
    def pdfs(self) -> int:
        return sum(len(c.pdfs) for c in self.carpetas)

    @property
    def mds(self) -> int:
        return sum(len(c.mds) for c in self.carpetas)

    @property
    def huerfanos(self) -> int:
        return sum(len(c.huerfanos) for c in self.carpetas)

    def total(self, *estados: str) -> int:
        return sum(c.contar(*estados) for c in self.carpetas)

    @property
    def paginas_pendientes(self) -> int:
        return sum(c.paginas_pendientes for c in self.carpetas)


# --------------------------------------------------------------------------- #
# Descubrimiento y auditoria
# --------------------------------------------------------------------------- #
def recorrer(
    raiz: Path,
    patron: re.Pattern,
    profundidad_max: int,
    ignorar: list[str] | None = None,
):
    """Recorre el arbol sin entrar en las carpetas Markdown.

    Devuelve (directorio, hijos, hijas_markdown, pdfs) por cada nivel.
    """
    pila: list[tuple[Path, int]] = [(raiz, 0)]
    patrones_ignorar = ignorar if ignorar is not None else ["~$*", "*.partial", "*.crdownload", "*.tmp"]

    while pila:
        actual, nivel = pila.pop()
        try:
            entradas = list(os.scandir(actual))
        except OSError:
            continue

        hijos: list[Path] = []
        markdown: list[Path] = []
        pdfs: list[Path] = []

        for entrada in entradas:
            nombre = entrada.name
            if nombre.startswith(".") or nombre.startswith("$"):
                continue
            try:
                if entrada.is_dir(follow_symlinks=False):
                    ruta_hija = Path(entrada.path)
                    if patron.match(nombre):
                        markdown.append(ruta_hija)
                    else:
                        hijos.append(ruta_hija)
                    continue
                if not entrada.is_file(follow_symlinks=False):
                    continue
            except OSError:
                continue
            if nombre.lower().endswith(".pdf") and not ignorado(nombre, patrones_ignorar):
                pdfs.append(Path(entrada.path))

        yield actual, hijos, markdown, pdfs

        if nivel < profundidad_max:
            for hijo in hijos:
                pila.append((hijo, nivel + 1))


def indice_markdown(markdown: Path) -> dict[str, Path]:
    """`.md` de una carpeta Markdown indexados por nombre normalizado."""
    try:
        mds = [Path(e.path) for e in os.scandir(markdown) if e.is_file() and e.name.lower().endswith(".md")]
    except OSError:
        return {}
    return {normalizar(p.stem): p for p in mds}


def evaluar_pdf(pdf: Path, md: Path | None) -> str:
    """Estado de un PDF frente a su `.md` homonimo (o None si no existe).

    Prioridad: OFFLINE -> FALTA -> REVISAR -> OK.

    La fecha del PDF no interviene: si el `.md` homonimo existe y no esta vacio,
    se da por bueno aunque el PDF sea mas moderno, para no reconvertir un PDF que
    probablemente se genero desde ese mismo `.md`.
    """
    if resolver_hook("es_offline", es_offline)(pdf):
        return "OFFLINE"
    if md is None:
        return "FALTA"
    try:
        if md.stat().st_size == 0:
            return "FALTA"
    except OSError:
        return "FALTA"
    if leer_marcador(md):
        return "REVISAR"
    return "OK"


def nombre_markdown_nuevo(config: dict) -> str:
    return config.get("nombre_markdown_nuevo") or "Markdown AI"


_AMBIGUAS_AVISADAS: set[str] = set()


def carpeta_de(pdf: Path, patron: re.Pattern, config: dict) -> tuple[Path, bool]:
    """Carpeta Markdown del PDF: la existente o la que habria que crear.

    Devuelve (ruta, nueva). Con varias carpetas Markdown en el mismo nivel se
    usa la primera por orden alfabetico y se advierte en stderr.
    """
    padre = pdf.parent
    try:
        markdowns = [
            Path(e.path)
            for e in os.scandir(padre)
            if e.is_dir(follow_symlinks=False) and patron.match(e.name)
        ]
    except OSError:
        markdowns = []
    if markdowns:
        ordenadas = sorted(markdowns, key=lambda p: p.name.casefold())
        elegida = ordenadas[0]
        if len(ordenadas) > 1:
            clave_aviso = str(padre).casefold()
            if clave_aviso not in _AMBIGUAS_AVISADAS:
                _AMBIGUAS_AVISADAS.add(clave_aviso)
                nombres = ", ".join(p.name for p in ordenadas)
                print(
                    f"AVISO: carpetas Markdown ambiguas en {padre}: {nombres} (se usa {elegida.name})",
                    file=sys.stderr,
                )
        return elegida, False
    return padre / nombre_markdown_nuevo(config), True


def auditar(
    raiz: Path,
    config: dict,
    profundidad: int | None = None,
    con_paginas: bool = True,
    incluir_sin_carpeta: bool = False,
) -> Resultado:
    """Audita el arbol. Con `incluir_sin_carpeta` tambien lista las carpetas
    con PDFs que aun no tienen carpeta Markdown (estado SIN_CARPETA), sin crear
    nada: es la materia prima de `--nuevos`.
    """
    patron = compilar_patron(config["carpeta_markdown"])
    maximo = config["profundidad_max"] if profundidad is None else profundidad
    ignorar = config.get("ignorar")

    carpetas: list[Carpeta] = []
    sin_activar = 0

    for actual, _hijos, markdowns, pdfs in recorrer(raiz, patron, maximo, ignorar=ignorar):
        if not markdowns:
            if not pdfs:
                continue
            if not incluir_sin_carpeta:
                sin_activar += 1
                continue
            nombre = nombre_markdown_nuevo(config)
            carpeta = Carpeta(padre=actual, markdown=actual / nombre, grafia=nombre, nueva=True)
            for pdf in sorted(pdfs, key=lambda p: p.name.casefold()):
                item = PdfEstado(ruta=pdf, estado="OFFLINE" if resolver_hook("es_offline", es_offline)(pdf) else "SIN_CARPETA")
                if item.estado == "SIN_CARPETA":
                    item.nota = f"creara {nombre}"
                carpeta.pdfs.append(item)
            carpetas.append(carpeta)
            continue

        # Convencion: una sola carpeta Markdown por carpeta de contenido.
        elegida = sorted(markdowns, key=lambda p: p.name.casefold())[0]
        carpeta = Carpeta(padre=actual, markdown=elegida, grafia=elegida.name)
        if len(markdowns) > 1:
            carpeta.ambiguas = [p.name for p in markdowns]

        indice = indice_markdown(elegida)
        carpeta.mds = sorted(indice.values(), key=lambda p: p.name.casefold())

        vistos: set[str] = set()
        for pdf in sorted(pdfs, key=lambda p: p.name.casefold()):
            clave = normalizar(pdf.stem)
            vistos.add(clave)
            estado = evaluar_pdf(pdf, indice.get(clave))

            item = PdfEstado(ruta=pdf, estado=estado)
            if estado != "OK" and con_paginas and estado != "OFFLINE":
                paginas, cifrado, error = sondear_pdf(pdf)
                item.paginas = paginas
                item.cifrado = cifrado
                if error:
                    item.estado = "ERROR"
                    item.nota = error
                elif cifrado:
                    item.estado = "CIFRADO"

            carpeta.pdfs.append(item)

        carpeta.huerfanos = [p for p in carpeta.mds if normalizar(p.stem) not in vistos]
        carpetas.append(carpeta)

    carpetas.sort(key=lambda c: str(c.padre).casefold())
    return Resultado(raiz=raiz, carpetas=carpetas, sin_activar=sin_activar, sin_paginas=not con_paginas)


def destino_md(carpeta: Carpeta, pdf: Path) -> Path:
    return carpeta.markdown / f"{pdf.stem}.md"


def paginas_revisar(borrador: Path) -> list[int]:
    try:
        texto = borrador.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    return sorted({int(m.group(1)) for m in RE_PAGINA_REVISAR.finditer(texto)})


@dataclass
class ResultadoSync:
    pdf: Path
    destino: Path
    estado: str
    revisar: list[int] = field(default_factory=list)
    nota: str = ""
    cobertura: float | None = None


def ruta_cola(config: dict, indicada: str | None = None) -> Path:
    if indicada:
        return expandir(indicada)
    return AQUI / str(config.get("cola") or "pendientes.txt")


def leer_cola(fichero: Path) -> list[str]:
    """Lineas utiles de la cola: ignora vacias y comentarios que empiezan por `#`."""
    try:
        texto = fichero.read_text(encoding="utf-8-sig", errors="replace")
    except OSError as exc:
        raise SystemExit(f"No se puede leer la cola {fichero}: {exc}") from exc
    return [l.strip() for l in texto.splitlines() if l.strip() and not l.lstrip().startswith("#")]


def resolver_rutas(entradas: list[str], config: dict) -> tuple[list[Path], list[str]]:
    """Expande rutas y carpetas a PDFs concretos.

    Una carpeta aporta sus PDFs de su propio nivel, no los de sus subcarpetas.
    Devuelve (rutas, entradas_que_no_existen) sin duplicados y en orden.
    """
    patrones_ignorar = config.get("ignorar", [])
    rutas: list[Path] = []
    faltan: list[str] = []
    vistos: set[str] = set()

    for entrada in entradas:
        ruta = expandir(entrada)
        if ruta.is_dir():
            try:
                candidatos = [
                    Path(e.path)
                    for e in os.scandir(ruta)
                    if e.is_file(follow_symlinks=False)
                    and e.name.lower().endswith(".pdf")
                    and not ignorado(e.name, patrones_ignorar)
                ]
            except OSError:
                faltan.append(entrada)
                continue
            candidatos.sort(key=lambda p: p.name.casefold())
        elif ruta.is_file() and ruta.name.lower().endswith(".pdf"):
            candidatos = [ruta]
        else:
            faltan.append(entrada)
            continue

        for pdf in candidatos:
            clave = str(pdf).casefold()
            if clave not in vistos:
                vistos.add(clave)
                rutas.append(pdf)

    return rutas, faltan


def escribir_cola(rutas: list[Path], fichero: Path) -> Path:
    lineas = [
        "# Cola de conversion pdf2md",
        "# Una ruta por linea. Borra las que NO quieras convertir.",
        "# Una carpeta aporta sus PDFs de su propio nivel (no entra en subcarpetas).",
        f"# Generada el {datetime.now():%Y-%m-%d %H:%M} con {len(rutas)} PDFs.",
        "",
    ]
    lineas.extend(str(r) for r in rutas)
    escribir_atomico(fichero, "\n".join(lineas) + "\n")
    return fichero


def pendientes_de(resultado: Resultado) -> list[tuple[Carpeta, PdfEstado]]:
    """Pares (carpeta, pdf) que necesitan trabajo, en orden de prioridad."""
    orden = {estado: i for i, estado in enumerate(ORDEN_ESTADOS)}
    items = [(c, p) for c in resultado.carpetas for p in c.pdfs if p.estado != "OK"]
    return sorted(items, key=lambda cp: (orden.get(cp[1].estado, 99), str(cp[1].ruta).casefold()))


def rutas_colables(resultados: list[Resultado]) -> list[Path]:
    """Solo lo que la cola puede convertir: ni offline, ni revisar, ni cifrado."""
    return [p.ruta for r in resultados for _c, p in pendientes_de(r) if p.estado in COLABLE]


def raices_por_defecto(config: dict) -> list[Path]:
    """Raices del config sin las que ya estan contenidas en otra."""
    candidatas = [expandir(v) for v in config.get("raices", {}).values()]
    elegidas: list[Path] = []
    for ruta in candidatas:
        propia = str(ruta).casefold().rstrip("\\/")
        if any(propia.startswith(str(o).casefold().rstrip("\\/") + os.sep) for o in elegidas):
            continue
        elegidas = [o for o in elegidas if not str(o).casefold().rstrip("\\/").startswith(propia + os.sep)]
        elegidas.append(ruta)
    return elegidas


def imprimir_lote(datos: dict) -> None:
    seco = datos.get("seco", False)
    res = datos.get("resumen", {})
    print(f"Lote pdf2md{' (simulacion)' if seco else ''}")
    print(
        f"Resumen: ok={res.get('ok', 0)}, falta={res.get('falta', 0)}, "
        f"procesados={res.get('procesados', 0)}, publicados={res.get('publicados', 0)}, "
        f"preparados={res.get('preparados', 0)}, errores={res.get('errores', 0)}, "
        f"revisar_md={res.get('revisar_md', 0)}, bloqueados={res.get('bloqueados', 0)}"
    )
    if res.get("omitidos_por_limite"):
        print(f"Omitidos por limite: {res['omitidos_por_limite']}")
    if res.get("fuera_de_alcance_sin_activar"):
        print(f"Carpetas sin activar (fuera de alcance): {res['fuera_de_alcance_sin_activar']}")
    print()
    for item in datos.get("items", []):
        pdf_nombre = Path(item["pdf"]).name
        estado = item.get("estado", "")
        vis = item.get("paginas_visuales", [])
        if estado == "publicado":
            print(f"  [PUBLICADO] {pdf_nombre}")
        elif estado == "preparado":
            print(f"  [PREPARADO] {pdf_nombre} ({len(vis)} pags visuales, estrategia_ia={item.get('estrategia_ia')})")
            print(f"              trabajo: {item.get('trabajo')}")
        elif estado == "error":
            print(f"  [ERROR    ] {pdf_nombre}: {item.get('error')}")
        else:
            print(f"  [{estado:<10}] {pdf_nombre}")
    if datos.get("revisar_md"):
        print("\n  Con bloques REVISAR en .md (no pisados):")
        for r in datos["revisar_md"]:
            print(f"    - {r['pdf']}")
    if datos.get("bloqueados"):
        print("\n  Bloqueados:")
        for b in datos["bloqueados"]:
            nota = f" ({b['nota']})" if b.get("nota") else ""
            print(f"    - [{b['estado']}] {b['pdf']}{nota}")
    print()


# --------------------------------------------------------------------------- #
# Presentacion
# --------------------------------------------------------------------------- #
def acortar(texto: str, ancho: int) -> str:
    return texto if len(texto) <= ancho else texto[: ancho - 1] + "…"


def tabla(resultado: Resultado) -> str:
    cabecera = f"{'Carpeta':<42} {'Grafia':<12} {'PDF':>4} {'MD':>4} {'Falta':>5} {'Revisar':>7} {'Huerf':>5} {'Pag':>5}"
    lineas = [cabecera, "-" * len(cabecera)]
    for c in resultado.carpetas:
        relativa = str(c.padre.relative_to(resultado.raiz)) if str(c.padre).startswith(str(resultado.raiz)) else str(c.padre)
        lineas.append(
            f"{acortar(relativa, 42):<42} {acortar(c.grafia, 12):<12} "
            f"{len(c.pdfs):>4} {len(c.mds):>4} {c.faltan:>5} {c.contar('REVISAR'):>7} "
            f"{len(c.huerfanos):>5} {c.paginas_pendientes:>5}"
        )
    totales = (
        f"{'TOTAL (' + str(len(resultado.carpetas)) + ' carpetas)':<42} {'':<12} "
        f"{resultado.pdfs:>4} {resultado.mds:>4} {resultado.total('FALTA', 'OFFLINE'):>5} "
        f"{resultado.total('REVISAR'):>7} "
        f"{resultado.huerfanos:>5} {resultado.paginas_pendientes:>5}"
    )
    lineas.append("-" * len(cabecera))
    lineas.append(totales)
    return "\n".join(lineas)


def detalle(resultado: Resultado) -> list[str]:
    lineas: list[str] = []
    for estado in ORDEN_ESTADOS:
        items = [(c, p) for c in resultado.carpetas for p in c.pdfs if p.estado == estado]
        if not items:
            continue
        lineas.append("")
        lineas.append(f"{TITULO_ESTADO[estado]} ({len(items)})")
        for carpeta, pdf in items:
            paginas = f"{pdf.paginas} pag" if pdf.paginas else ("pag ?" if resultado.sin_paginas else "0 pag")
            nota = f"  [{pdf.nota}]" if pdf.nota else ""
            lineas.append(f"  - {paginas:>7}  {carpeta.padre}\\{pdf.nombre}{nota}")

    huerfanos = [(c, h) for c in resultado.carpetas for h in c.huerfanos]
    if huerfanos:
        lineas.append("")
        lineas.append(f".md SIN PDF CORRESPONDIENTE ({len(huerfanos)}) - solo se listan, no se tocan")
        for carpeta, huerfano in huerfanos:
            lineas.append(f"  - {huerfano}")

    ambiguas = [c for c in resultado.carpetas if c.ambiguas]
    if ambiguas:
        lineas.append("")
        lineas.append("CARPETAS AMBIGUAS (varias carpetas Markdown en el mismo nivel)")
        for carpeta in ambiguas:
            lineas.append(f"  - {carpeta.padre}: {', '.join(carpeta.ambiguas)} (se usa {carpeta.markdown.name})")

    lineas.append("")
    if resultado.sin_activar:
        lineas.append(
            f"Carpetas con PDFs y sin carpeta Markdown: {resultado.sin_activar} "
            "(fuera de alcance por convencion, no se tocan; prueba --nuevos)"
        )
    return lineas


def informe_markdown(resultado: Resultado) -> str:
    ahora = datetime.now().strftime("%Y-%m-%d %H:%M")
    cabecera = [
        "# Auditoria pdf2md",
        "",
        f"- Fecha: {ahora}",
        f"- Raiz: `{resultado.raiz}`",
        "- Modo: solo lectura (no se ha modificado ningun PDF ni .md)",
        "",
        "```text",
        tabla(resultado),
        "```",
    ]
    return "\n".join(cabecera + detalle(resultado)) + "\n"


def resumen_json(resultado: Resultado) -> dict:
    return {
        "raiz": str(resultado.raiz),
        "fecha": datetime.now().isoformat(timespec="seconds"),
        "sin_paginas": resultado.sin_paginas,
        "totales": {
            "carpetas": len(resultado.carpetas),
            "pdfs": resultado.pdfs,
            "mds": resultado.mds,
            "faltan": resultado.total("FALTA", "OFFLINE"),
            "revisar": resultado.total("REVISAR"),
            "cifrados": resultado.total("CIFRADO"),
            "errores": resultado.total("ERROR"),
            "sin_carpeta": resultado.total("SIN_CARPETA"),
            "huerfanos": resultado.huerfanos,
            "paginas_pendientes": resultado.paginas_pendientes,
            "sin_activar": resultado.sin_activar,
        },
        "carpetas": [
            {
                "padre": str(c.padre),
                "markdown": str(c.markdown),
                "grafia": c.grafia,
                "nueva": c.nueva,
                "pdfs": len(c.pdfs),
                "mds": len(c.mds),
                "faltan": c.faltan,
                "paginas_pendientes": c.paginas_pendientes,
                "ambiguas": c.ambiguas,
                "huerfanos": [str(h) for h in c.huerfanos],
                "pendientes": [
                    {
                        "pdf": str(p.ruta),
                        "estado": p.estado,
                        "paginas": p.paginas,
                        "cifrado": p.cifrado,
                        "nota": p.nota,
                    }
                    for p in c.pdfs
                    if p.estado != "OK"
                ],
            }
            for c in resultado.carpetas
        ],
    }


def resumen_sync(
    resultados: list[ResultadoSync],
    carpetas: list[Carpeta],
    omitidos: int,
    seco: bool,
) -> dict:
    return {
        "fecha": datetime.now().isoformat(timespec="seconds"),
        "seco": seco,
        "carpetas": [str(c.padre) for c in carpetas],
        "omitidos_por_limite": omitidos,
        "totales": dict(Counter(r.estado for r in resultados)),
        "resultados": [
            {
                "pdf": str(r.pdf),
                "md": str(r.destino),
                "estado": r.estado,
                "paginas_visuales": r.revisar,
                "nota": r.nota,
            }
            for r in resultados
        ],
    }


def imprimir_sync(
    raiz: Path | None,
    resultados: list[ResultadoSync],
    carpetas: list[Carpeta] | None,
    omitidos: int,
    seco: bool,
) -> None:
    marcas = {
        "CONVERTIDO": "OK  ",
        "SALTADO": "--  ",
        "VISUAL": "VIS ",
        "BLOQUEADO": "BLOQ",
        "ERROR": "ERR ",
        "PENDIENTE": "PEND",
    }
    print(f"Sincronizacion pdf2md{' (simulacion)' if seco else ''} - {raiz or 'cola'}")
    if carpetas is not None:
        print(f"Carpetas objetivo: {len(carpetas)}")
    print()
    for r in resultados:
        try:
            relativo = str(r.pdf.relative_to(raiz)) if raiz else str(r.pdf)
        except ValueError:
            relativo = str(r.pdf)
        extra = f"  paginas visuales: {r.revisar}" if r.revisar else ""
        print(f"  [{marcas.get(r.estado, r.estado)}] {relativo}{extra}")
        if r.estado == "CONVERTIDO":
            print(f"         -> {r.destino}  ({r.nota})")
        elif r.nota:
            print(f"         {r.nota}")

    totales = Counter(r.estado for r in resultados)
    resumen = ", ".join(f"{estado.lower()}={n}" for estado, n in sorted(totales.items()))
    if omitidos:
        resumen += f", omitidos por limite={omitidos}"
    print()
    print(f"Resumen: {resumen or 'nada que hacer'}")


def imprimir_nuevos(resultados: list[Resultado], fichero: Path | None = None) -> None:
    total = 0
    for resultado in resultados:
        items = pendientes_de(resultado)
        total += len(items)
        print(f"Nuevos y pendientes - {resultado.raiz}")
        print()
        if not items:
            print("  Nada pendiente: todo tiene su .md al dia.")
        for carpeta, pdf in items:
            try:
                relativa = str(pdf.ruta.relative_to(resultado.raiz))
            except ValueError:
                relativa = str(pdf.ruta)
            extra = ""
            if pdf.estado == "SIN_CARPETA":
                extra = f"  (creara {carpeta.grafia})"
            elif pdf.estado == "FALTA":
                extra = f"  -> {carpeta.padre.name}\\{carpeta.grafia}\\{pdf.ruta.stem}.md"
            nota = f"  [{pdf.nota}]" if pdf.nota and not extra else ""
            print(f"  [{pdf.estado:<11}] {relativa}{extra}{nota}")
        por_estado = Counter(p.estado for _c, p in items)
        detalle_estados = ", ".join(f"{e.lower()}={n}" for e, n in por_estado.items())
        print()
        print(f"  {len(items)} PDFs" + (f": {detalle_estados}" if detalle_estados else ""))
        colables = sum(1 for _c, p in items if p.estado in COLABLE)
        if colables != len(items):
            print(f"  A la cola irian {colables}; el resto necesita descarga o revision visual.")
        print()

    if fichero is not None:
        rutas = rutas_colables(resultados)
        escribir_cola(rutas, fichero)
        print(f"Cola escrita: {fichero}  ({len(rutas)} rutas; borra las que no quieras)")
    elif total:
        print("Siguiente paso: --nuevos --escribir  y luego  --pendientes [--ejecutar]")


def imprimir_preparar(datos: dict, faltan: list[str], seco: bool) -> None:
    print(f"Preparacion pdf2md (Fase 2){' (simulacion)' if seco else ''}")
    print(f"Modelo visual: {datos.get('modelo_visual')}")
    pdfs = datos.get("pdfs", [])
    print(f"Total PDFs procesados: {len(pdfs)}")
    print()
    for item in pdfs:
        pdf_nombre = Path(item["pdf"]).name
        estado = item.get("estado", "")
        vis = item.get("paginas_visuales", [])
        if estado == "publicado":
            print(f"  [PUBLICADO] {pdf_nombre} -> sin paginas visuales, publicado directamente")
        elif estado == "preparado":
            print(f"  [PREPARADO] {pdf_nombre} ({len(vis)} pags visuales: {vis})")
            print(f"              trabajo: {item.get('trabajo')}")
        elif estado == "error":
            print(f"  [ERROR    ] {pdf_nombre}: {item.get('error')}")
        else:
            print(f"  [{estado:<10}] {pdf_nombre}")
    for f in faltan:
        print(f"  [FALTA    ] Entrada no encontrada: {f}")
    print()
    if any(item.get("estado") == "preparado" for item in pdfs):
        print("Siguiente paso:")
        print("  1. Abre el subagente pdf-visual en OpenCode para cada carpeta de trabajo.")
        print("  2. Publica con: python sincronizar.py --publicar <PDF|--todos>")

