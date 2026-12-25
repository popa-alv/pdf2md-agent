# -*- coding: utf-8 -*-
"""Interfaz de linea de comandos (CLI) de pdf2md."""
from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from datetime import datetime
from pathlib import Path

from .auditoria import (
    auditar,
    detalle,
    escribir_cola,
    imprimir_lote,
    imprimir_nuevos,
    imprimir_preparar,
    imprimir_sync,
    informe_markdown,
    leer_cola,
    pendientes_de,
    raices_por_defecto,
    resolver_rutas,
    resumen_json,
    resumen_sync,
    ruta_cola,
    rutas_colables,
    tabla,
)
from .config import (
    AQUI,
    CONFIG_POR_DEFECTO,
    expandir,
    leer_config,
    resolver_hook,
    resolver_skill,
    ruta_trabajo_base,
    sin_acentos,
)
from .fase2 import (
    ejecutar_lote,
    mostrar_estado,
    preparar_cola,
    publicar_todos,
    publicar_uno,
    resolver_pdf_publicar,
    sincronizar,
    sincronizar_rutas,
)
from .referencia import crear_ficha_referencia

def diagnostico(config: dict) -> int:
    print(f"Python           : {sys.version.split()[0]} ({sys.executable})")
    print(f"Config           : {CONFIG_POR_DEFECTO}")
    print(f"Carpeta proyecto : {AQUI}")
    for exe in ("pdftotext", "pdfinfo", "pdftoppm", "tesseract"):
        print(f"{exe:<17}: {shutil.which(exe) or 'NO ENCONTRADO'}")
    try:
        import pymupdf  # noqa: F401

        print("PyMuPDF          : OK")
    except Exception:  # noqa: BLE001
        print("PyMuPDF          : NO DISPONIBLE (se usara pdfinfo)")

    trabajo = ruta_trabajo_base(config)
    print(f"Carpeta trabajo  : {trabajo} ({'OK' if trabajo.is_dir() else 'se creara'})")

    skill = resolver_skill(config)
    skill_ok = (skill / "scripts" / "preparar_pdf.py").is_file()
    print(f"Skill conversion : {skill} ({'OK' if skill_ok else 'NO ENCONTRADA'})")

    agente_repo = AQUI / "agents" / "pdf-visual.md"
    agente_user = expandir(r"%USERPROFILE%\.config\opencode\agents\pdf-visual.md")
    user_instalado = False
    try:
        user_instalado = agente_user.is_file()
    except OSError:
        user_instalado = False

    def _leer_modelo_agente(ruta: Path) -> str:
        try:
            txt = ruta.read_text(encoding="utf-8", errors="replace")
            m = re.search(r"^model:\s*([^\r\n]+)", txt, re.MULTILINE)
            return m.group(1).strip() if m else "desconocido"
        except OSError:
            return "desconocido"

    esperado = config.get("conversion", {}).get("modelo_visual", "")
    if user_instalado:
        mod = _leer_modelo_agente(agente_user)
        coincide = " (coincide con config)" if mod == esperado else f" (AVISO: config espera {esperado})"
        print(f"Agente visual    : {agente_user} [modelo: {mod}]{coincide}")
    elif agente_repo.is_file():
        mod = _leer_modelo_agente(agente_repo)
        coincide = "" if mod == esperado else f" (AVISO: config espera {esperado})"
        print(
            f"Agente visual    : NO INSTALADO en OpenCode (plantilla del repo: {agente_repo} [modelo: {mod}]{coincide})"
        )
    else:
        print("Agente visual    : NO INSTALADO (plantilla no encontrada)")

    print()
    print("Raices configuradas:")
    for nombre, ruta in config.get("raices", {}).items():
        camino = expandir(ruta)
        print(f"  {nombre:<12} {'OK ' if camino.is_dir() else 'NO '} {camino}")
    return 0


def resolver_raiz(valor: str | None, config: dict) -> Path:
    if not valor:
        nombres = ", ".join(config.get("raices", {})) or "(ninguna)"
        raise SystemExit(f"Indica la raiz a auditar. Nombres disponibles: {nombres}")
    if valor in config.get("raices", {}):
        return expandir(config["raices"][valor])
    return expandir(valor)


def main(argv: list[str] | None = None) -> int:
    for flujo in (sys.stdout, sys.stderr):
        try:
            flujo.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001
            pass

    parser = argparse.ArgumentParser(description="Auditoría y conversión PDF -> Markdown AI/IA")
    parser.add_argument("--auditar", nargs="?", const="", metavar="RAIZ", help="auditoría de solo lectura")
    parser.add_argument("--sincronizar", nargs="?", const="", metavar="RAIZ", help="convierte los PDFs pendientes (solo texto)")
    parser.add_argument("--nuevos", nargs="?", const="", metavar="RAIZ", help="lista todo lo que necesita conversión, incluidas carpetas sin Markdown AI (sin RAIZ: todas)")
    parser.add_argument("--pendientes", nargs="?", const="", metavar="FICHERO", help="plan de la cola pendientes.txt (sin FICHERO: la del config)")
    parser.add_argument("--preparar", nargs="?", const="", metavar="FICHERO", help="prepara los PDFs de la cola para la Fase 2 determinista")
    parser.add_argument("--lote", nargs="?", const="", metavar="RAIZ", help="audita carpetas activadas y prepara en lote los PDFs pendientes")
    parser.add_argument("--publicar", nargs="?", const="", metavar="PDF", help="publica un PDF preparado (ensamblar, lint, cobertura y publicar)")
    parser.add_argument("--referencia", nargs="+", metavar="PDF", help="genera ficha .md ligera de referencia para uno o más PDFs visuales")
    parser.add_argument("--motivo", default="", metavar="TEXTO", help="con --referencia: motivo de la ficha de referencia")
    parser.add_argument("--todos", action="store_true", help="con --publicar: publica todos los PDFs preparados con visuales*.md listo")
    parser.add_argument("--ignorar-cobertura", action="store_true", help="con --publicar: publica con aviso si falla la cobertura textual")
    parser.add_argument("--estado", action="store_true", help="muestra el estado de avance de la Fase 2 (fase2.json)")
    parser.add_argument("--ejecutar", action="store_true", help="con --pendientes: ejecuta la conversión en disco")
    parser.add_argument("--escribir", action="store_true", help="con --nuevos: vuelca la cola en pendientes.txt")
    parser.add_argument("--carpeta", metavar="FILTRO", help="limita a carpetas cuya ruta contenga FILTRO")
    parser.add_argument("--limite", type=int, default=None, help="máximo de PDFs a procesar en esta pasada")
    parser.add_argument("--seco", action="store_true", help="simula la operación sin escribir nada en disco")
    parser.add_argument("--clave", action="store_true", help="examen tipo test: extrae la clave de recuadros amarillos sin usar visión")
    parser.add_argument("--diagnostico", action="store_true", help="comprueba dependencias, rutas, skill, agente y raíces")
    parser.add_argument("--json", action="store_true", help="salida en formato JSON")
    parser.add_argument("--sin-informe", action="store_true", help="no guarda el informe de auditoría en disco")
    parser.add_argument("--sin-paginas", action="store_true", help="no abre los PDFs para contar páginas (más rápido)")
    parser.add_argument("--profundidad", type=int, default=None, help="profundidad máxima de recorrido de carpetas")
    args = parser.parse_args(argv)

    config = resolver_hook("leer_config", leer_config)()
    if args.diagnostico:
        return diagnostico(config)

    flujos = [
        n for n in ("auditar", "sincronizar", "nuevos", "pendientes", "preparar", "lote", "publicar", "referencia", "estado")
        if getattr(args, n) is not None and getattr(args, n) is not False
    ]
    if len(flujos) != 1:
        parser.error("usa uno de --auditar, --sincronizar, --nuevos, --pendientes, --preparar, --lote, --publicar, --referencia o --estado (y --diagnostico)")
    if args.ejecutar and args.pendientes is None:
        parser.error("--ejecutar solo tiene sentido con --pendientes")
    if args.escribir and args.nuevos is None:
        parser.error("--escribir solo tiene sentido con --nuevos")
    if args.todos and args.publicar is None:
        parser.error("--todos solo tiene sentido con --publicar")
    if args.ignorar_cobertura and args.publicar is None:
        parser.error("--ignorar-cobertura solo tiene sentido con --publicar")
    if args.motivo and args.referencia is None:
        parser.error("--motivo solo tiene sentido con --referencia")
    if args.limite is not None and args.limite < 0:
        parser.error("--limite debe ser >= 0")
    if args.profundidad is not None and args.profundidad < 0:
        parser.error("--profundidad debe ser >= 0")
    if args.publicar is not None:
        if args.todos and args.publicar not in ("", "--todos"):
            parser.error("no combines una ruta con --todos")
        if not args.todos and args.publicar == "":
            parser.error("con --publicar indica un PDF o usa --todos")

    if args.estado:
        return mostrar_estado(config, json_output=args.json)

    if args.referencia is not None:
        resultados = [
            crear_ficha_referencia(expandir(ruta), config, motivo=args.motivo, seco=args.seco)
            for ruta in args.referencia
        ]
        if args.json:
            print(json.dumps(resumen_sync(resultados, [], 0, args.seco), ensure_ascii=False, indent=2))
        else:
            imprimir_sync(None, resultados, None, 0, args.seco)
        hay_error = any(r.estado == "ERROR" for r in resultados)
        return 1 if hay_error else 0

    if args.lote is not None:
        if args.lote:
            raices = [resolver_raiz(args.lote, config)]
        else:
            raices = raices_por_defecto(config) or [resolver_raiz(None, config)]
        existentes = []
        for raiz in raices:
            if not raiz.is_dir():
                print(f"AVISO: la raiz no existe y se omite: {raiz}", file=sys.stderr)
                continue
            existentes.append(raiz)
        if not existentes:
            print("ERROR: ninguna raiz existe", file=sys.stderr)
            return 2
        datos_lote = ejecutar_lote(
            existentes,
            config,
            filtro=args.carpeta,
            profundidad=args.profundidad,
            limite=args.limite,
            seco=args.seco,
            clave=args.clave,
        )
        if args.json:
            print(json.dumps(datos_lote, ensure_ascii=False, indent=2))
        else:
            imprimir_lote(datos_lote)
        return 1 if datos_lote["resumen"]["errores"] > 0 else 0

    if args.preparar is not None:
        fichero = resolver_hook("ruta_cola", ruta_cola)(config, args.preparar or None)
        if not fichero.is_file():
            print(f"ERROR: no existe la cola {fichero}", file=sys.stderr)
            print("Genera una con: --nuevos --escribir", file=sys.stderr)
            return 2
        datos_fase2, faltan, errores = preparar_cola(fichero, config, seco=args.seco, limite=args.limite)
        if args.json:
            print(json.dumps(datos_fase2, ensure_ascii=False, indent=2))
        else:
            imprimir_preparar(datos_fase2, faltan, args.seco)
        return 1 if (faltan or errores) else 0

    if args.publicar is not None:
        if args.todos or args.publicar == "--todos":
            resultados, avisos = publicar_todos(
                config, clave=args.clave, seco=args.seco, ignorar_cobertura=args.ignorar_cobertura
            )
            if args.json:
                salida_json = resumen_sync(resultados, [], 0, args.seco)
                salida_json["avisos"] = avisos
                print(json.dumps(salida_json, ensure_ascii=False, indent=2))
            else:
                imprimir_sync(None, resultados, None, 0, args.seco)
                if avisos:
                    print("\n  Avisos:")
                    for a in avisos:
                        print(f"    - {a}")
            hay_error = any(r.estado == "ERROR" for r in resultados)
            return 1 if hay_error else 0
        pdf = resolver_pdf_publicar(args.publicar, config)
        if not pdf:
            print(f"ERROR: no se encontro el PDF correspondiente a '{args.publicar}'", file=sys.stderr)
            return 2
        res, corregir, avisos = publicar_uno(
            pdf, config, clave=args.clave, seco=args.seco, ignorar_cobertura=args.ignorar_cobertura
        )
        if args.json:
            print(json.dumps({
                "pdf": str(res.pdf),
                "md": str(res.destino),
                "estado": res.estado,
                "nota": res.nota,
                "corregir_paginas": corregir,
                "avisos": avisos,
            }, ensure_ascii=False, indent=2))
        else:
            imprimir_sync(None, [res], None, 0, args.seco)
            if corregir:
                print(f"\n  ATENCION: Corrige las siguientes paginas en visuales.md: {corregir}")
            if avisos:
                print("\n  Avisos:")
                for a in avisos:
                    print(f"    - {a}")
        return 1 if res.estado == "ERROR" else 0

    if args.nuevos is not None:
        if args.nuevos:
            raices = [resolver_raiz(args.nuevos, config)]
        else:
            raices = raices_por_defecto(config) or [resolver_raiz(None, config)]
        existentes = []
        for raiz in raices:
            if not raiz.is_dir():
                print(f"AVISO: la raiz no existe y se omite: {raiz}", file=sys.stderr)
                continue
            existentes.append(raiz)
        if not existentes:
            print("ERROR: ninguna raiz existe", file=sys.stderr)
            return 2
        resultados = [auditar(r, config, args.profundidad, con_paginas=False, incluir_sin_carpeta=True) for r in existentes]
        if args.carpeta:
            aguja = sin_acentos(args.carpeta).casefold()
            for resultado in resultados:
                resultado.carpetas = [
                    c for c in resultado.carpetas if aguja in sin_acentos(str(c.padre)).casefold()
                ]
        if args.json:
            if args.escribir:
                escribir_cola(rutas_colables(resultados), resolver_hook("ruta_cola", ruta_cola)(config))
            datos = [
                dict(resumen_json(r), pendientes=[str(p.ruta) for _c, p in pendientes_de(r)])
                for r in resultados
            ]
            print(json.dumps(datos, ensure_ascii=False, indent=2))
        else:
            imprimir_nuevos(resultados, resolver_hook("ruta_cola", ruta_cola)(config) if args.escribir else None)
        return 0

    if args.pendientes is not None:
        fichero = resolver_hook("ruta_cola", ruta_cola)(config, args.pendientes or None)
        if not fichero.is_file():
            print(f"ERROR: no existe la cola {fichero}", file=sys.stderr)
            print("Genera una con: --nuevos --escribir", file=sys.stderr)
            return 2
        rutas, faltan = resolver_rutas(leer_cola(fichero), config)
        for entrada in faltan:
            print(f"AVISO: ruta inexistente o sin PDFs, se omite: {entrada}", file=sys.stderr)
        resultados, omitidos = sincronizar_rutas(
            rutas,
            config,
            seco=args.seco or not args.ejecutar,
            clave=args.clave,
            limite=args.limite,
        )
        if args.json:
            print(json.dumps(resumen_sync(resultados, [], omitidos, args.seco or not args.ejecutar), ensure_ascii=False, indent=2))
        else:
            imprimir_sync(None, resultados, None, 0 if omitidos is None else omitidos, args.seco or not args.ejecutar)
            if not args.ejecutar:
                print("Simulacion: anade --ejecutar para convertir.")
        hay_error = any(r.estado == "ERROR" for r in resultados)
        return 1 if (faltan or hay_error) else 0

    if args.sincronizar is not None:
        raiz = resolver_raiz(args.sincronizar, config)
        if not raiz.is_dir():
            print(f"ERROR: la raiz no existe: {raiz}", file=sys.stderr)
            return 2
        resultados, carpetas, omitidos = sincronizar(
            raiz,
            config,
            filtro=args.carpeta,
            limite=args.limite,
            seco=args.seco,
            clave=args.clave,
            profundidad=args.profundidad,
        )
        if args.json:
            print(json.dumps(resumen_sync(resultados, carpetas, omitidos, args.seco), ensure_ascii=False, indent=2))
        else:
            imprimir_sync(raiz, resultados, carpetas, omitidos, args.seco)
        hay_error = any(r.estado == "ERROR" for r in resultados)
        return 1 if hay_error else 0

    raiz = resolver_raiz(args.auditar, config)
    if not raiz.is_dir():
        print(f"ERROR: la raiz no existe: {raiz}", file=sys.stderr)
        return 2

    resultado = auditar(raiz, config, args.profundidad, con_paginas=not args.sin_paginas)

    if args.json:
        print(json.dumps(resumen_json(resultado), ensure_ascii=False, indent=2))
    else:
        print(f"Auditoria pdf2md - {raiz}")
        print()
        print(tabla(resultado))
        for linea in detalle(resultado):
            print(linea)

    if not args.sin_informe:
        destino = expandir(config["informes"])
        destino.mkdir(parents=True, exist_ok=True)
        sello = datetime.now().strftime("%Y-%m-%d %H:%M")
        nombre = f"auditoria-{sello}-{raiz.name}.md"
        archivo = destino / re.sub(r'[<>:"/\\|?*]', "_", nombre)
        archivo.write_text(informe_markdown(resultado), encoding="utf-8", newline="\n")
        if args.json:
            print(f"Informe: {archivo}", file=sys.stderr)
        else:
            print()
            print(f"Informe: {archivo}")

    return 0

