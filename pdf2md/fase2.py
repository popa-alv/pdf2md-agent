# -*- coding: utf-8 -*-
"""Orquestacion de Fase 2: preparacion, lint, cobertura, publicacion y lotes."""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
import tempfile
import time
from collections import Counter
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from .auditoria import (
    Carpeta,
    ResultadoSync,
    auditar,
    carpeta_de,
    destino_md,
    evaluar_pdf,
    indice_markdown,
    leer_cola,
    paginas_revisar,
    resolver_rutas,
    ruta_cola,
)
from .clave import escribir_visuales_texto, extraer_resaltados, seccion_clave
from .config import (
    COLABLE,
    apartar_corrupto,
    compilar_patron,
    correr,
    es_offline,
    escribir_atomico,
    expandir,
    mtime,
    nombre_trabajo,
    normalizar,
    resolver_hook,
    resolver_skill,
    ruta_trabajo_base,
    sin_acentos,
    sondear_pdf,
)
from .lint import archivos_visuales, leer_visuales_trabajo, lint_markdown

@contextmanager
def bloqueo_fase2(config: dict, timeout: float = 10.0):
    """Lock ligero multiplataforma alrededor de mutaciones de fase2.json."""
    lock_path = ruta_fase2(config).with_suffix(".json.lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fh = lock_path.open("a+b")
    adquirido = False
    inicio = time.monotonic()
    try:
        while True:
            try:
                if os.name == "nt":
                    import msvcrt

                    fh.seek(0)
                    msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                adquirido = True
                break
            except OSError:
                if time.monotonic() - inicio >= timeout:
                    break
                time.sleep(0.05)
        yield
    finally:
        if adquirido:
            try:
                if os.name == "nt":
                    import msvcrt

                    fh.seek(0)
                    msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
        fh.close()


def firma_pdf(pdf: Path) -> dict:
    """Firma basica de tamano y mtime para detectar cambios en el PDF."""
    try:
        st = pdf.stat()
        return {"tam": st.st_size, "mtime": int(st.st_mtime)}
    except OSError:
        return {}


def archivar_si_cambio(pdf: Path, trabajo: Path) -> Path | None:
    """Archiva visuales*.md, revisar*.md y encabezados.txt si la firma del PDF difiere de resumen.json."""
    resumen = trabajo / "resumen.json"
    if not resumen.is_file():
        return None
    try:
        datos = json.loads(resumen.read_text(encoding="utf-8"))
        if not isinstance(datos, dict):
            return None
        firma = datos.get("firma", {})
    except Exception:
        return None
    actual = firma_pdf(pdf)
    if not actual or (firma.get("tam") == actual.get("tam") and firma.get("mtime") == actual.get("mtime")):
        return None
    viejos = [*trabajo.glob("visuales*.md"), *trabajo.glob("revisar*.md"), trabajo / "encabezados.txt"]
    viejos = [f for f in viejos if f.is_file()]
    if not viejos:
        return None
    destino = trabajo / f"previo-{datetime.now():%Y%m%d-%H%M%S}"
    destino.mkdir(parents=True, exist_ok=True)
    for f in viejos:
        try:
            os.replace(f, destino / f.name)
        except OSError:
            pass
    return destino


def guardar_firma(pdf: Path, trabajo: Path) -> None:
    """Guarda o actualiza la firma del PDF en resumen.json."""
    resumen = trabajo / "resumen.json"
    datos: dict = {}
    if resumen.is_file():
        try:
            leido = json.loads(resumen.read_text(encoding="utf-8"))
            if isinstance(leido, dict):
                datos = leido
            else:
                apartar_corrupto(resumen, "contenido no es objeto JSON")
        except Exception as exc:
            apartar_corrupto(resumen, f"JSON invalido: {exc}")
            datos = {}
    actual = firma_pdf(pdf)
    firma = datos.get("firma") or {}
    if actual and any(firma.get(clave) != valor for clave, valor in actual.items()):
        datos["firma"] = {**firma, **actual}
        try:
            escribir_atomico(resumen, json.dumps(datos, ensure_ascii=False, indent=2))
        except OSError:
            pass


def _parsear_salida_cobertura(salida: str, error: str, codigo: int) -> tuple[float | None, str]:
    """Parsea la salida de verificar_cobertura.py (--json o texto legacy)."""
    texto = (salida or "").strip()
    if texto.startswith("{"):
        try:
            datos = json.loads(texto)
            if isinstance(datos, dict):
                cob = datos.get("cobertura")
                cobertura = float(cob) if isinstance(cob, (int, float)) else None
                resumen = f"cobertura {cobertura}%" if cobertura is not None else (datos.get("estado") or "verificado")
                return cobertura, resumen
        except ValueError:
            pass
    m_cob = re.search(r"(\d+(?:\.\d+)?)\s*%", salida or error)
    cobertura = float(m_cob.group(1)) if (codigo == 0 or (codigo != 2 and m_cob)) and m_cob else None
    detalle = (salida or error).strip().replace("\n", " ")[:300]
    return cobertura, detalle


def convertir_uno(
    pdf: Path,
    destino: Path,
    config: dict,
    clave: bool = False,
    ya_preparado: bool = False,
) -> ResultadoSync:
    """Prepara, ensambla y verifica un PDF, y solo entonces lo publica."""
    if resolver_hook("es_offline", es_offline)(pdf):
        return ResultadoSync(pdf, destino, "BLOQUEADO", nota="offline (placeholder de OneDrive)")

    trabajo = ruta_trabajo_base(config) / nombre_trabajo(pdf)
    scripts = resolver_skill(config) / "scripts"

    if not ya_preparado:
        trabajo.mkdir(parents=True, exist_ok=True)
        archivar_si_cambio(pdf, trabajo)

        codigo, salida, error = resolver_hook("correr", correr)([sys.executable, str(scripts / "preparar_pdf.py"), str(pdf), str(trabajo)])
        if codigo != 0:
            return ResultadoSync(pdf, destino, "ERROR", nota=(error or salida).strip()[:300])

        guardar_firma(pdf, trabajo)

    borrador = trabajo / "borrador.md"
    if not borrador.is_file():
        return ResultadoSync(pdf, destino, "ERROR", nota="preparar no genero borrador.md")

    revisar = paginas_revisar(borrador)
    if revisar and not clave:
        return ResultadoSync(
            pdf, destino, "VISUAL", revisar=revisar,
            nota=f"{len(revisar)} paginas pendientes de transcripcion visual",
        )
    if revisar:
        # Modo examen: el unico contenido "grafico" son los resaltados.
        escribir_visuales_texto(trabajo, revisar)

    final = trabajo / "final.md"
    if final.exists():
        try:
            final.unlink()
        except OSError:
            pass
    codigo, salida, error = resolver_hook("correr", correr)([sys.executable, str(scripts / "ensamblar_md.py"), str(trabajo), str(final)])
    if codigo != 0 or not final.is_file():
        return ResultadoSync(pdf, destino, "ERROR", nota=(error or salida).strip()[:300])

    codigo, salida, error = resolver_hook("correr", correr)(
        [sys.executable, str(scripts / "verificar_cobertura.py"), str(pdf), str(final), "--trabajo", str(trabajo), "--json"]
    )
    if codigo not in (0, 2):
        return ResultadoSync(pdf, destino, "ERROR", nota=(salida or error).strip()[:300])
    cobertura, _ = _parsear_salida_cobertura(salida, error, codigo)
    if codigo != 0:
        cobertura = None
    nota = "verificacion no aplicable (sin capa de texto)" if codigo == 2 else "verificacion OK"

    if clave:
        resaltados = extraer_resaltados(pdf)
        seccion = seccion_clave(resaltados)
        if seccion:
            with final.open("a", encoding="utf-8", newline="\n") as fh:
                fh.write(seccion)
            nota += f" + clave de {len(resaltados)} paginas"

    destino.parent.mkdir(parents=True, exist_ok=True)
    if destino.exists() and config.get("conversion", {}).get("sobrescribir_con_bak", True):
        shutil.copy2(destino, destino.with_name(destino.name + ".bak"))
    try:
        os.replace(final, destino)
    except OSError:
        shutil.move(str(final), str(destino))

    return ResultadoSync(pdf, destino, "CONVERTIDO", nota=nota, cobertura=cobertura)


def sincronizar(
    raiz: Path,
    config: dict,
    filtro: str | None = None,
    limite: int | None = None,
    seco: bool = False,
    clave: bool = False,
    profundidad: int | None = None,
) -> tuple[list[ResultadoSync], list[Carpeta], int]:
    """Convierte los PDFs pendientes de las carpetas activadas.

    Devuelve (resultados, carpetas afectadas, omitidos por limite).
    """
    auditoria = auditar(raiz, config, profundidad=profundidad, con_paginas=False)
    carpetas = auditoria.carpetas
    if filtro:
        aguja = sin_acentos(filtro).casefold()
        carpetas = [c for c in carpetas if aguja in sin_acentos(str(c.padre)).casefold()]

    resultados: list[ResultadoSync] = []
    pendientes = 0
    omitidos = 0

    for carpeta in carpetas:
        for pdf in carpeta.pdfs:
            destino = destino_md(carpeta, pdf.ruta)

            if pdf.estado == "OK":
                resultados.append(ResultadoSync(pdf.ruta, destino, "SALTADO", nota="ya convertido y sin marcas"))
                continue
            if pdf.estado == "REVISAR":
                resultados.append(ResultadoSync(pdf.ruta, destino, "BLOQUEADO", nota="el .md conserva bloques REVISAR"))
                continue
            if pdf.estado in ("OFFLINE", "CIFRADO"):
                resultados.append(ResultadoSync(pdf.ruta, destino, "BLOQUEADO", nota=pdf.estado.lower()))
                continue
            if pdf.estado == "SIN_CARPETA":
                # Un barrido nunca crea carpetas Markdown (invariante 3).
                resultados.append(
                    ResultadoSync(pdf.ruta, destino, "BLOQUEADO", nota="sin carpeta Markdown: usa --pendientes")
                )
                continue

            if limite is not None and pendientes >= limite:
                omitidos += 1
                continue
            pendientes += 1

            if seco:
                resultados.append(ResultadoSync(pdf.ruta, destino, "PENDIENTE", nota="simulacion: --seco"))
                continue

            resultados.append(convertir_uno(pdf.ruta, destino, config, clave=clave))

    return resultados, carpetas, omitidos


def sincronizar_rutas(
    rutas: list[Path],
    config: dict,
    seco: bool = False,
    clave: bool = False,
    limite: int | None = None,
) -> tuple[list[ResultadoSync], int]:
    """Convierte exactamente las rutas pedidas, creando la carpeta Markdown si
    la peticion es explicita. Devuelve (resultados, omitidos_por_limite).
    """
    patron = compilar_patron(config["carpeta_markdown"])
    resultados: list[ResultadoSync] = []
    omitidos = 0
    pendientes = 0

    cache_carpeta: dict[str, tuple[Path, bool]] = {}
    cache_indice: dict[str, dict[str, Path]] = {}

    for pdf in rutas:
        clave_padre = str(pdf.parent).casefold()
        if clave_padre not in cache_carpeta:
            cache_carpeta[clave_padre] = carpeta_de(pdf, patron, config)
        markdown, nueva = cache_carpeta[clave_padre]
        clave_md = str(markdown).casefold()
        if clave_md not in cache_indice:
            cache_indice[clave_md] = indice_markdown(markdown)
        destino = markdown / f"{pdf.stem}.md"
        estado = evaluar_pdf(pdf, cache_indice[clave_md].get(normalizar(pdf.stem)))

        if estado == "OK":
            resultados.append(ResultadoSync(pdf, destino, "SALTADO", nota="ya convertido y sin marcas"))
            continue
        if estado == "REVISAR":
            resultados.append(ResultadoSync(pdf, destino, "BLOQUEADO", nota="el .md conserva bloques REVISAR"))
            continue
        if estado == "OFFLINE":
            resultados.append(ResultadoSync(pdf, destino, "BLOQUEADO", nota="offline (placeholder de OneDrive)"))
            continue

        if limite is not None and pendientes >= limite:
            omitidos += 1
            continue
        pendientes += 1

        if seco:
            nota = f"creara {markdown.name}" if nueva else "simulacion"
            resultados.append(ResultadoSync(pdf, destino, "PENDIENTE", nota=nota))
            continue

        resultados.append(convertir_uno(pdf, destino, config, clave=clave))

    return resultados, omitidos


def extraer_contexto_y_bloques(
    borrador_texto: str,
    paginas_revisar: set[int],
    trabajo: Path,
) -> dict[int, dict]:
    """Extrae contexto de encabezados y datos de render de cada pagina REVISAR."""
    lineas = borrador_texto.splitlines()
    ultimo_encabezado = "(inicio del documento)"
    pagina_actual: int | None = None
    bloques: dict[int, dict] = {}

    re_inicio_pag = re.compile(r"<!--\s*(?:REVISAR\s+)?pág\.\s*(\d+)(.*?)(?:-->|$)")
    re_motivo = re.compile(r"motivos?=([^\s|]+)")
    re_render = re.compile(r"(?:render=)?([^\s|]+\.png)")

    en_codigo = False
    en_revisar = False

    for linea in lineas:
        s = linea.strip()
        if s.startswith("```") or s.startswith("~~~"):
            en_codigo = not en_codigo
            if en_revisar:
                continue

        if not en_codigo and not en_revisar and s.startswith("#"):
            ultimo_encabezado = s

        m_pag = re_inicio_pag.search(linea)
        if m_pag:
            p = int(m_pag.group(1))
            pagina_actual = p
            en_revisar = (p in paginas_revisar)
            if en_revisar:
                resto = m_pag.group(2)
                motivo_match = re_motivo.search(resto)
                render_match = re_render.search(resto)
                motivo = motivo_match.group(1) if motivo_match else ""
                render_rel = render_match.group(1) if render_match else ""
                sin_render = "sin render" in resto.casefold()

                render_path = None
                trabajo_res = trabajo.resolve()
                if render_rel and not sin_render:
                    candidato = (trabajo / render_rel).resolve()
                    try:
                        es_seguro = candidato.is_relative_to(trabajo_res)
                    except ValueError:
                        es_seguro = False
                    if es_seguro and candidato.is_file():
                        render_path = candidato
                if not render_path and not sin_render:
                    render_dir = trabajo / "render"
                    for patron_png in (f"pagina-{p:03d}.png", f"pagina-{p:02d}.png", f"pagina-{p}.png", f"page-{p}.png"):
                        c = render_dir / patron_png
                        if c.is_file():
                            render_path = c.resolve()
                            break

                bloques[p] = {
                    "encabezado": ultimo_encabezado,
                    "motivo": motivo,
                    "render": render_path,
                    "marcador": linea.strip(),
                    "lineas": [],
                }
            continue

        if s == "<!-- /REVISAR -->":
            en_revisar = False
            continue

        if en_revisar and pagina_actual in bloques:
            if not (s.startswith("```") or s.startswith("~~~")):
                bloques[pagina_actual]["lineas"].append(linea)

    return bloques


def formatear_bloque_revisar(p: int, datos: dict) -> str:
    render_val = datos.get("render")
    render_str = f"`{render_val}`" if render_val else "sin render (transcribir desde texto o renderizar bajo demanda)"
    encabezado = datos.get("encabezado", "")
    motivo = datos.get("motivo", "")
    marcador = datos.get("marcador", f"<!-- REVISAR pág. {p} -->")
    lineas_texto = "\n".join(datos.get("lineas", [])).strip()

    partes = [
        f"## Página {p}",
        f"- **Render**: {render_str}",
        f"- **Contexto previo**: {encabezado}",
    ]
    if motivo:
        partes.append(f"- **Motivo**: {motivo}")
    partes.append("")
    partes.append(marcador)
    if lineas_texto:
        partes.append("")
        partes.append("### Texto extraído como referencia:")
        partes.append("```text")
        partes.append(lineas_texto)
        partes.append("```")
    partes.append("")
    return "\n".join(partes)


def generar_revisar_md(
    trabajo: Path,
    borrador_texto: str,
    paginas: list[int],
    max_bloque: int = 40,
) -> list[Path]:
    """Genera revisar.md (o troceado en bloques) conteniendo solo las paginas REVISAR."""
    if not paginas:
        return []
    max_bloque = max(1, int(max_bloque))
    bloques = extraer_contexto_y_bloques(borrador_texto, set(paginas), trabajo)
    rutas_creadas: list[Path] = []

    if len(paginas) <= max_bloque:
        contenido = [
            f"# Páginas para revisión visual ({len(paginas)} páginas)",
            "",
            "> Transcribe en visuales-01.md, visuales-02.md... o en visuales.md con <!-- pág. N --> por cada bloque.",
            "",
        ]
        for p in paginas:
            datos = bloques.get(p, {})
            contenido.append(formatear_bloque_revisar(p, datos))
        archivo = trabajo / "revisar.md"
        escribir_atomico(archivo, "\n".join(contenido) + "\n")
        rutas_creadas.append(archivo)
        return rutas_creadas

    # Mas de max_bloque: trocear en bloques
    num_bloques = (len(paginas) + max_bloque - 1) // max_bloque
    indice_lineas = [
        f"# Páginas para revisión visual ({len(paginas)} páginas divididas en {num_bloques} bloques)",
        "",
        "> Procesa cada archivo de bloque por separado escribiendo en visuales-01.md, visuales-02.md... o en visuales.md.",
        "",
    ]
    for b_idx in range(num_bloques):
        sub_pags = paginas[b_idx * max_bloque : (b_idx + 1) * max_bloque]
        nombre_sub = f"revisar-{b_idx + 1:02d}.md"
        archivo_sub = trabajo / nombre_sub
        sub_contenido = [
            f"# Revisión visual - Bloque {b_idx + 1} ({len(sub_pags)} páginas: {sub_pags[0]} a {sub_pags[-1]})",
            "",
        ]
        for p in sub_pags:
            datos = bloques.get(p, {})
            sub_contenido.append(formatear_bloque_revisar(p, datos))
        escribir_atomico(archivo_sub, "\n".join(sub_contenido) + "\n")
        rutas_creadas.append(archivo_sub)
        indice_lineas.append(f"- Bloque {b_idx + 1}: `{nombre_sub}` (págs. {sub_pags[0]} a {sub_pags[-1]})")

    indice_archivo = trabajo / "revisar.md"
    escribir_atomico(indice_archivo, "\n".join(indice_lineas) + "\n")
    rutas_creadas.insert(0, indice_archivo)
    return rutas_creadas


def ruta_fase2(config: dict) -> Path:
    return ruta_trabajo_base(config) / "fase2.json"


def leer_fase2(config: dict) -> dict:
    f = ruta_fase2(config)
    defecto = {
        "modelo_visual": config.get("conversion", {}).get("modelo_visual", "opencode/nemotron-3.5-super-vl-free"),
        "fecha": datetime.now().isoformat(timespec="seconds"),
        "pdfs": [],
    }
    if not f.is_file():
        return defecto
    try:
        datos = json.loads(f.read_text(encoding="utf-8"))
        if not isinstance(datos, dict):
            apartar_corrupto(f, "contenido no es objeto JSON")
            return defecto
        return datos
    except Exception as exc:
        apartar_corrupto(f, f"JSON invalido: {exc}")
        return defecto


def guardar_fase2(datos: dict, config: dict) -> None:
    f = ruta_fase2(config)
    escribir_atomico(f, json.dumps(datos, ensure_ascii=False, indent=2))


def actualizar_estado_fase2(
    pdf: Path,
    config: dict,
    estado: str,
    cobertura: float | None = None,
    error: str | None = None,
    clave_publicada: bool | None = None,
    ignorar_cobertura_publicada: bool | None = None,
) -> None:
    with bloqueo_fase2(config):
        fase2 = leer_fase2(config)
        clave_pdf = str(pdf).casefold()
        encontrado = False
        for item in fase2.get("pdfs", []):
            if str(item.get("pdf", "")).casefold() == clave_pdf:
                item["estado"] = estado
                item["intentos"] = item.get("intentos", 0) + 1
                item["cobertura"] = cobertura
                item["error"] = error
                if clave_publicada is not None:
                    item["clave_publicada"] = clave_publicada
                if ignorar_cobertura_publicada is not None:
                    item["ignorar_cobertura_publicada"] = ignorar_cobertura_publicada
                encontrado = True
                break
        if not encontrado:
            patron = compilar_patron(config["carpeta_markdown"])
            markdown, _ = carpeta_de(pdf, patron, config)
            destino = markdown / f"{pdf.stem}.md"
            trabajo = ruta_trabajo_base(config) / nombre_trabajo(pdf)
            nuevo_item = {
                "pdf": str(pdf),
                "trabajo": str(trabajo),
                "destino": str(destino),
                "paginas": None,
                "paginas_visuales": [],
                "tablas": [],
                "estrategia": "subagente",
                "estado": estado,
                "intentos": 1,
                "cobertura": cobertura,
                "error": error,
            }
            if clave_publicada is not None:
                nuevo_item["clave_publicada"] = clave_publicada
            if ignorar_cobertura_publicada is not None:
                nuevo_item["ignorar_cobertura_publicada"] = ignorar_cobertura_publicada
            fase2.setdefault("pdfs", []).append(nuevo_item)
        guardar_fase2(fase2, config)


def preparar_uno(pdf: Path, config: dict, seco: bool = False, clave: bool = False) -> dict:
    """Prepara un PDF individual: borrador, renders, firma y revisar.md."""
    patron = compilar_patron(config["carpeta_markdown"])
    markdown, _ = carpeta_de(pdf, patron, config)
    destino = markdown / f"{pdf.stem}.md"
    trabajo = ruta_trabajo_base(config) / nombre_trabajo(pdf)

    if resolver_hook("es_offline", es_offline)(pdf):
        return {
            "pdf": str(pdf),
            "trabajo": str(trabajo),
            "destino": str(destino),
            "paginas": None,
            "paginas_visuales": [],
            "tablas": [],
            "capa_de_texto": None,
            "paginas_render": [],
            "paginas_ocr": [],
            "archivos_revisar": [],
            "visuales_existentes": [p.name for p in archivos_visuales(trabajo)],
            "estrategia": "bloqueado",
            "estrategia_ia": "bloqueado",
            "modo_visual_directo": False,
            "motivo_visual_directo": None,
            "clave": bool(clave),
            "estado": "bloqueado",
            "intentos": 0,
            "cobertura": None,
            "error": "offline (placeholder de OneDrive)",
        }

    paginas = sondear_pdf(pdf)[0] if seco else None

    if seco:
        return {
            "pdf": str(pdf),
            "trabajo": str(trabajo),
            "destino": str(destino),
            "paginas": paginas,
            "paginas_visuales": [],
            "tablas": [],
            "capa_de_texto": None,
            "paginas_render": [],
            "paginas_ocr": [],
            "archivos_revisar": [],
            "visuales_existentes": [p.name for p in archivos_visuales(trabajo)],
            "estrategia": "simulacion",
            "estrategia_ia": "simulacion",
            "modo_visual_directo": False,
            "motivo_visual_directo": None,
            "clave": bool(clave),
            "estado": "pendiente_simulacion",
            "intentos": 0,
            "cobertura": None,
            "error": None,
        }

    trabajo.mkdir(parents=True, exist_ok=True)
    archivar_si_cambio(pdf, trabajo)
    scripts = resolver_skill(config) / "scripts"

    codigo, salida, error = resolver_hook("correr", correr)([sys.executable, str(scripts / "preparar_pdf.py"), str(pdf), str(trabajo)])
    if codigo != 0:
        return {
            "pdf": str(pdf),
            "trabajo": str(trabajo),
            "destino": str(destino),
            "paginas": paginas,
            "paginas_visuales": [],
            "tablas": [],
            "capa_de_texto": None,
            "paginas_render": [],
            "paginas_ocr": [],
            "archivos_revisar": [],
            "visuales_existentes": [p.name for p in archivos_visuales(trabajo)],
            "estrategia": "error",
            "estrategia_ia": "error",
            "modo_visual_directo": False,
            "motivo_visual_directo": None,
            "estado": "error",
            "intentos": 1,
            "cobertura": None,
            "error": (error or salida).strip()[:300],
        }

    guardar_firma(pdf, trabajo)
    borrador = trabajo / "borrador.md"
    if not borrador.is_file():
        return {
            "pdf": str(pdf),
            "trabajo": str(trabajo),
            "destino": str(destino),
            "paginas": paginas,
            "paginas_visuales": [],
            "tablas": [],
            "capa_de_texto": None,
            "paginas_render": [],
            "paginas_ocr": [],
            "archivos_revisar": [],
            "visuales_existentes": [p.name for p in archivos_visuales(trabajo)],
            "estrategia": "error",
            "estrategia_ia": "error",
            "modo_visual_directo": False,
            "motivo_visual_directo": None,
            "estado": "error",
            "intentos": 1,
            "cobertura": None,
            "error": "preparar no genero borrador.md",
        }

    resumen_datos: dict = {}
    resumen_path = trabajo / "resumen.json"
    if resumen_path.is_file():
        try:
            leido = json.loads(resumen_path.read_text(encoding="utf-8", errors="replace"))
            if isinstance(leido, dict):
                resumen_datos = leido
        except Exception:
            resumen_datos = {}

    if paginas is None:
        pag_res = resumen_datos.get("paginas")
        if isinstance(pag_res, int):
            paginas = pag_res
    if paginas is None:
        paginas = sondear_pdf(pdf)[0]
    tablas = resumen_datos.get("paginas_tabla")
    if not isinstance(tablas, list):
        tablas = resumen_datos.get("tablas")
    if not isinstance(tablas, list):
        tablas = []
    capa_de_texto = resumen_datos.get("capa_de_texto")
    paginas_render = resumen_datos.get("paginas_a_revisar_visualmente")
    if not isinstance(paginas_render, list):
        paginas_render = resumen_datos.get("paginas_render")
    if not isinstance(paginas_render, list):
        paginas_render = []
    paginas_ocr = resumen_datos.get("paginas_ocr")
    if not isinstance(paginas_ocr, list):
        paginas_ocr = []
    visuales_existentes = [p.name for p in archivos_visuales(trabajo)]

    motivo_visual_directo: str | None = None
    if capa_de_texto is False:
        motivo_visual_directo = "sin capa de texto"
    elif isinstance(paginas, int) and paginas > 0 and len(paginas_render) * 2 >= paginas:
        motivo_visual_directo = f"{len(paginas_render)}/{paginas} paginas requieren render"
    modo_visual_directo = motivo_visual_directo is not None

    revisar = paginas_revisar(borrador)

    if not revisar:
        # Sin páginas visuales: publicar directamente sin repetir preparar_pdf.py
        res_sync = convertir_uno(pdf, destino, config, clave=clave, ya_preparado=True)
        return {
            "pdf": str(pdf),
            "trabajo": str(trabajo),
            "destino": str(destino),
            "paginas": paginas,
            "paginas_visuales": [],
            "tablas": tablas,
            "capa_de_texto": capa_de_texto,
            "paginas_render": paginas_render,
            "paginas_ocr": paginas_ocr,
            "archivos_revisar": [],
            "visuales_existentes": visuales_existentes,
            "estrategia": "directo",
            "estrategia_ia": "directo",
            "modo_visual_directo": modo_visual_directo,
            "motivo_visual_directo": motivo_visual_directo,
            "estado": "publicado" if res_sync.estado == "CONVERTIDO" else res_sync.estado.lower(),
            "intentos": 1,
            "cobertura": res_sync.cobertura,
            "error": res_sync.nota if res_sync.estado == "ERROR" else None,
        }

    # Con páginas visuales: generar revisar.md y registrar para subagente
    max_bloque = int(config.get("conversion", {}).get("bloques_paginas", 40))
    borrador_txt = borrador.read_text(encoding="utf-8", errors="replace")
    rutas_revisar = generar_revisar_md(trabajo, borrador_txt, revisar, max_bloque=max_bloque)
    if len(rutas_revisar) > 1:
        archivos_revisar = [str(p) for p in rutas_revisar[1:]]
    else:
        archivos_revisar = [str(p) for p in rutas_revisar]

    estrategia_ia = (
        "sesion_principal"
        if isinstance(paginas, int) and paginas <= 80 and len(revisar) <= 15
        else "subagente"
    )

    return {
        "pdf": str(pdf),
        "trabajo": str(trabajo),
        "destino": str(destino),
        "paginas": paginas,
        "paginas_visuales": revisar,
        "tablas": tablas,
        "capa_de_texto": capa_de_texto,
        "paginas_render": paginas_render,
        "paginas_ocr": paginas_ocr,
        "archivos_revisar": archivos_revisar,
        "visuales_existentes": visuales_existentes,
        "estrategia": "subagente",
        "estrategia_ia": estrategia_ia,
        "modo_visual_directo": modo_visual_directo,
        "motivo_visual_directo": motivo_visual_directo,
        "clave": bool(clave),
        "estado": "preparado",
        "intentos": 0,
        "cobertura": None,
        "error": None,
    }


def preparar_cola(
    fichero: Path,
    config: dict,
    seco: bool = False,
    limite: int | None = None,
) -> tuple[dict, list[str], int]:
    """Prepara todos los PDFs colables de la cola y genera fase2.json."""
    rutas, faltan = resolver_rutas(leer_cola(fichero), config)
    patron = compilar_patron(config["carpeta_markdown"])
    cache_carpeta: dict[str, tuple[Path, bool]] = {}
    cache_indice: dict[str, dict[str, Path]] = {}

    candidatos: list[Path] = []
    for pdf in rutas:
        clave_padre = str(pdf.parent).casefold()
        if clave_padre not in cache_carpeta:
            cache_carpeta[clave_padre] = carpeta_de(pdf, patron, config)
        markdown, _ = cache_carpeta[clave_padre]
        clave_md = str(markdown).casefold()
        if clave_md not in cache_indice:
            cache_indice[clave_md] = indice_markdown(markdown)
        estado = evaluar_pdf(pdf, cache_indice[clave_md].get(normalizar(pdf.stem)))
        if estado in COLABLE:
            candidatos.append(pdf)

    if limite is not None:
        candidatos = candidatos[:limite]

    resultados = _preparar_en_lote(candidatos, config, seco=seco)
    fase2 = _fusionar_en_fase2(resultados, config, escribir=not seco)
    errores = sum(1 for r in resultados if r.get("estado") == "error")
    return fase2, faltan, errores


def resolver_pdf_publicar(entrada: str, config: dict) -> Path | None:
    """Resuelve la entrada dada a un archivo PDF existente (rechaza no-PDF y ambiguedades)."""
    p = expandir(entrada)
    if p.is_file() and p.suffix.lower() == ".pdf":
        return p
    entrada_norm = normalizar(entrada.strip())

    def _dedup(coincidencias: list[Path]) -> Path | None:
        unicas: dict[str, Path] = {}
        for c in coincidencias:
            if c.is_file() and c.suffix.lower() == ".pdf":
                unicas[str(c.resolve()).casefold()] = c
        if len(unicas) == 1:
            return next(iter(unicas.values()))
        if len(unicas) > 1:
            opciones = ", ".join(str(x) for x in sorted(unicas.values(), key=lambda x: str(x).casefold()))
            print(f"ERROR: coincidencia ambigua para '{entrada}': {opciones}", file=sys.stderr)
        return None

    fase2 = leer_fase2(config)
    coincidencias_f2: list[Path] = []
    for item in fase2.get("pdfs", []):
        pdf_path = Path(item.get("pdf", ""))
        trabajo_path = Path(item.get("trabajo", ""))
        if (
            entrada_norm == normalizar(pdf_path.name)
            or entrada_norm == normalizar(pdf_path.stem)
            or entrada_norm == normalizar(trabajo_path.name)
            or entrada_norm == normalizar(str(pdf_path))
            or entrada_norm == normalizar(str(trabajo_path))
        ):
            coincidencias_f2.append(pdf_path)
    if coincidencias_f2:
        return _dedup(coincidencias_f2)

    cola = ruta_cola(config)
    if cola.is_file():
        rutas, _ = resolver_rutas(leer_cola(cola), config)
        coincidencias_cola = [
            r for r in rutas
            if (
                entrada_norm == normalizar(r.name)
                or entrada_norm == normalizar(r.stem)
                or entrada_norm == normalizar(str(r))
            )
        ]
        if coincidencias_cola:
            return _dedup(coincidencias_cola)
    return None


def publicar_uno(
    pdf: Path,
    config: dict,
    clave: bool = False,
    seco: bool = False,
    ignorar_cobertura: bool = False,
) -> tuple[ResultadoSync, list[int], list[str]]:
    """Ensambla, lint, verifica cobertura y publica atómicamente un PDF con Fase 2 resuelta."""
    patron = compilar_patron(config["carpeta_markdown"])
    markdown, _ = carpeta_de(pdf, patron, config)
    destino = markdown / f"{pdf.stem}.md"
    trabajo = ruta_trabajo_base(config) / nombre_trabajo(pdf)
    scripts = resolver_skill(config) / "scripts"

    if resolver_hook("es_offline", es_offline)(pdf):
        return (
            ResultadoSync(pdf, destino, "BLOQUEADO", nota="offline (placeholder de OneDrive)"),
            [],
            [],
        )

    vis_archivos = archivos_visuales(trabajo)
    if not vis_archivos:
        nota = f"no existe visuales*.md en {trabajo}"
        if not seco:
            actualizar_estado_fase2(pdf, config, estado="error", error=nota)
        return ResultadoSync(pdf, destino, "ERROR", nota=nota), [], []

    visuales_texto = leer_visuales_trabajo(trabajo)
    borrador = trabajo / "borrador.md"
    revisar = paginas_revisar(borrador) if borrador.is_file() else []

    tmp_ctx = tempfile.TemporaryDirectory() if seco else None
    try:
        if tmp_ctx is not None:
            final = Path(tmp_ctx.name) / "final.md"
        else:
            final = trabajo / "final.md"
            if final.exists():
                try:
                    final.unlink()
                except OSError:
                    pass

        codigo, salida, error = resolver_hook("correr", correr)([sys.executable, str(scripts / "ensamblar_md.py"), str(trabajo), str(final)])
        if codigo != 0 or not final.is_file():
            nota = f"ensamblar fallo: {(error or salida).strip()[:300]}"
            if not seco:
                actualizar_estado_fase2(pdf, config, estado="error", error=nota)
            return ResultadoSync(pdf, destino, "ERROR", nota=nota), [], []

        final_texto = final.read_text(encoding="utf-8", errors="replace")

        texto_ext_dict: dict[int, str] = {}
        if borrador.is_file():
            bloques_ext = extraer_contexto_y_bloques(
                borrador.read_text(encoding="utf-8", errors="replace"), set(revisar), trabajo
            )
            texto_ext_dict = {p: "\n".join(d["lineas"]) for p, d in bloques_ext.items()}

        lint_res = lint_markdown(
            final_texto,
            revisar_paginas=revisar,
            visuales_texto=visuales_texto,
            texto_extraido_por_pagina=texto_ext_dict,
        )
        if not lint_res.es_valido:
            paginas_corregir = set()
            for e in lint_res.errores:
                m_p = re.search(r"[Pp]ágina\s*(\d+)", e)
                if m_p:
                    paginas_corregir.add(int(m_p.group(1)))
            if not paginas_corregir:
                paginas_corregir = set(revisar)
            lista_corregir = sorted(paginas_corregir)
            nota = "lint fallo: " + "; ".join(lint_res.errores)
            if not seco:
                actualizar_estado_fase2(pdf, config, estado="error_lint", error=nota)
            return (
                ResultadoSync(pdf, destino, "ERROR", revisar=lista_corregir, nota=nota[:300]),
                lista_corregir,
                lint_res.avisos,
            )

        codigo, salida, error = resolver_hook("correr", correr)(
            [
                sys.executable,
                str(scripts / "verificar_cobertura.py"),
                str(pdf),
                str(final),
                "--trabajo",
                str(trabajo),
                "--json",
            ]
        )
        cobertura, detalle_cob = _parsear_salida_cobertura(salida, error, codigo)
        avisos_salida = list(lint_res.avisos)
        error_fase2: str | None = None

        if codigo not in (0, 2):
            if not ignorar_cobertura:
                nota = "cobertura fallo: " + detalle_cob
                if not seco:
                    actualizar_estado_fase2(pdf, config, estado="error_cobertura", cobertura=cobertura, error=nota)
                return ResultadoSync(pdf, destino, "ERROR", revisar=revisar, nota=nota), revisar, avisos_salida
            aviso_cob = (
                f"PUBLICADO CON AVISO: cobertura {cobertura}% ({detalle_cob})"
                if cobertura is not None
                else f"PUBLICADO CON AVISO: {detalle_cob}"
            )
            avisos_salida.append(aviso_cob)
            error_fase2 = aviso_cob
            cob_txt = f"cobertura {cobertura}% ignorada" if cobertura is not None else "cobertura ignorada"
        elif codigo == 2:
            cob_txt = "cobertura no verificable (sin texto extraído)"
        else:
            cob_txt = f"cobertura {cobertura}%" if cobertura is not None else "verificación textual correcta"

        if seco:
            return (
                ResultadoSync(pdf, destino, "PENDIENTE", nota=f"simulación ({cob_txt})", cobertura=cobertura),
                [],
                avisos_salida,
            )

        if clave:
            resaltados = extraer_resaltados(pdf)
            seccion = seccion_clave(resaltados)
            if seccion:
                with final.open("a", encoding="utf-8", newline="\n") as fh:
                    fh.write(seccion)

        destino.parent.mkdir(parents=True, exist_ok=True)
        if destino.exists() and config.get("conversion", {}).get("sobrescribir_con_bak", True):
            shutil.copy2(destino, destino.with_name(destino.name + ".bak"))
        try:
            os.replace(final, destino)
        except OSError:
            shutil.move(str(final), str(destino))

        actualizar_estado_fase2(
            pdf,
            config,
            estado="publicado",
            cobertura=cobertura,
            error=error_fase2,
            clave_publicada=bool(clave),
            ignorar_cobertura_publicada=bool(ignorar_cobertura),
        )

        nota_pub = f"publicado con aviso ({cob_txt})" if error_fase2 else f"publicado OK ({cob_txt})"
        return ResultadoSync(pdf, destino, "CONVERTIDO", nota=nota_pub, cobertura=cobertura), [], avisos_salida
    finally:
        if tmp_ctx is not None:
            tmp_ctx.cleanup()


def publicar_todos(
    config: dict,
    clave: bool = False,
    seco: bool = False,
    ignorar_cobertura: bool = False,
) -> tuple[list[ResultadoSync], list[str]]:
    """Publica todos los PDFs en fase2.json que tengan visuales*.md preparado."""
    fase2 = leer_fase2(config)
    base_trabajo = ruta_trabajo_base(config).resolve()
    resultados: list[ResultadoSync] = []
    avisos_acumulados: list[str] = []

    for item in fase2.get("pdfs", []):
        pdf = Path(item.get("pdf", ""))
        trabajo = Path(item.get("trabajo", ""))
        if not pdf.is_file() or pdf.suffix.lower() != ".pdf":
            continue
        try:
            trabajo_ok = trabajo.resolve().is_relative_to(base_trabajo)
        except (OSError, ValueError):
            trabajo_ok = False
        if not trabajo_ok:
            print(f"AVISO: ruta de trabajo fuera de la base permitida, se omite: {trabajo}", file=sys.stderr)
            continue
        vis_archivos = archivos_visuales(trabajo)
        if vis_archivos:
            clave_efectiva = bool(clave or item.get("clave"))
            if item.get("estado") == "publicado":
                patron = compilar_patron(config["carpeta_markdown"])
                markdown, _ = carpeta_de(pdf, patron, config)
                destino = markdown / f"{pdf.stem}.md"
                borrador = trabajo / "borrador.md"
                ultimo_mtime = max(
                    [mtime(p) for p in vis_archivos] + ([mtime(borrador)] if borrador.is_file() else []),
                    default=0.0,
                )
                clave_prev = bool(item.get("clave_publicada", False))
                ignorar_prev = bool(item.get("ignorar_cobertura_publicada", False))
                if (
                    destino.is_file()
                    and mtime(destino) >= ultimo_mtime
                    and clave_efectiva == clave_prev
                    and bool(ignorar_cobertura) == ignorar_prev
                ):
                    resultados.append(ResultadoSync(pdf, destino, "SALTADO", nota="ya publicado"))
                    continue
            res, _corregir, avisos = publicar_uno(
                pdf, config, clave=clave_efectiva, seco=seco, ignorar_cobertura=ignorar_cobertura
            )
            resultados.append(res)
            avisos_acumulados.extend(avisos)

    return resultados, avisos_acumulados


def mostrar_estado(config: dict, json_output: bool = False) -> int:
    """Muestra el progreso de la Fase 2 consultando fase2.json."""
    fase2 = leer_fase2(config)
    if json_output:
        print(json.dumps(fase2, ensure_ascii=False, indent=2))
        return 0
    pdfs = fase2.get("pdfs", [])
    print(f"Estado de Fase 2 ({ruta_fase2(config)})")
    print(f"Modelo visual: {fase2.get('modelo_visual')}")
    if not pdfs:
        print("\n  No hay PDFs en fase2.json. Usa --preparar para procesar una tanda.")
        return 0

    totales = Counter(p.get("estado", "desconocido") for p in pdfs)
    resumen = ", ".join(f"{k}={v}" for k, v in sorted(totales.items()))
    print(f"Total registrados: {len(pdfs)} ({resumen})\n")

    for item in pdfs:
        pdf_nombre = Path(item["pdf"]).name
        estado = item.get("estado", "")
        vis = item.get("paginas_visuales", [])
        intentos = item.get("intentos", 0)
        cobertura = item.get("cobertura")
        cob_str = f", cobertura: {cobertura}%" if cobertura is not None else ""
        trabajo_str = item.get("trabajo", "")
        trabajo = Path(trabajo_str) if trabajo_str else None
        vis_archivos = archivos_visuales(trabajo) if trabajo else []
        if vis_archivos and estado == "preparado":
            etiqueta_vis = vis_archivos[0].name if len(vis_archivos) == 1 else f"{len(vis_archivos)} visuales*.md"
            vis_status = f" [{etiqueta_vis} LISTO]"
        else:
            vis_status = ""

        print(f"  [{estado:<14}] {pdf_nombre} (intentos: {intentos}{cob_str}){vis_status}")
        if estado == "preparado":
            print(f"                   pags visuales: {vis}")
            print(f"                   trabajo: {item.get('trabajo')}")
        elif estado == "publicado" and item.get("error"):
            print(f"                   aviso: {item.get('error')}")
        elif "error" in estado:
            print(f"                   error: {item.get('error')}")
    print()
    return 0


def ejecutar_lote(
    raices: list[Path],
    config: dict,
    filtro: str | None = None,
    profundidad: int | None = None,
    limite: int | None = None,
    seco: bool = False,
    clave: bool = False,
) -> dict:
    """Audita carpetas activadas y prepara en lote los PDFs FALTA."""
    ok = 0
    fuera_de_alcance_sin_activar = 0
    faltantes: list[Path] = []
    revisar_md: list[dict] = []
    bloqueados: list[dict] = []

    aguja = sin_acentos(filtro).casefold() if filtro else None

    for raiz in raices:
        aud = auditar(raiz, config, profundidad=profundidad, con_paginas=False, incluir_sin_carpeta=False)
        fuera_de_alcance_sin_activar += aud.sin_activar
        carpetas = aud.carpetas
        if aguja is not None:
            carpetas = [c for c in carpetas if aguja in sin_acentos(str(c.padre)).casefold()]

        for carpeta in carpetas:
            for pdf in carpeta.pdfs:
                if pdf.estado == "OK":
                    ok += 1
                elif pdf.estado == "FALTA":
                    faltantes.append(pdf.ruta)
                elif pdf.estado == "REVISAR":
                    revisar_md.append({
                        "pdf": str(pdf.ruta),
                        "md": str(destino_md(carpeta, pdf.ruta)),
                        "estado": pdf.estado,
                    })
                elif pdf.estado in ("OFFLINE", "CIFRADO", "ERROR"):
                    bloqueados.append({
                        "pdf": str(pdf.ruta),
                        "estado": pdf.estado,
                        "nota": pdf.nota,
                    })

    if limite is not None:
        objetivos = faltantes[:limite]
        omitidos_por_limite = max(0, len(faltantes) - len(objetivos))
    else:
        objetivos = faltantes
        omitidos_por_limite = 0

    items = _preparar_en_lote(objetivos, config, seco=seco, clave=clave)
    if not seco and items:
        _fusionar_en_fase2(items, config, escribir=True)

    return {
        "fecha": datetime.now().isoformat(timespec="seconds"),
        "seco": seco,
        "raices": [str(r) for r in raices],
        "resumen": {
            "ok": ok,
            "falta": len(faltantes),
            "procesados": len(items),
            "publicados": sum(1 for it in items if it.get("estado") == "publicado"),
            "preparados": sum(1 for it in items if it.get("estado") == "preparado"),
            "errores": sum(1 for it in items if it.get("estado") == "error"),
            "omitidos_por_limite": omitidos_por_limite,
            "revisar_md": len(revisar_md),
            "bloqueados": len(bloqueados),
            "fuera_de_alcance_sin_activar": fuera_de_alcance_sin_activar,
        },
        "items": items,
        "revisar_md": revisar_md,
        "bloqueados": bloqueados,
    }



def _preparar_en_lote(
    candidatos: list[Path],
    config: dict,
    *,
    seco: bool = False,
    clave: bool = False,
) -> list[dict]:
    """Prepara una lista de PDFs en serie o en paralelo con manejo uniforme de errores."""
    if not candidatos:
        return []
    if seco:
        return [preparar_uno(pdf, config, seco=True, clave=clave) for pdf in candidatos]
    paralelo = max(1, int(config.get("conversion", {}).get("preparar_en_paralelo", 2)))
    if paralelo <= 1 or len(candidatos) <= 1:
        return [preparar_uno(pdf, config, seco=False, clave=clave) for pdf in candidatos]

    from concurrent.futures import ThreadPoolExecutor, as_completed

    resultados: list[dict] = []
    with ThreadPoolExecutor(max_workers=paralelo) as executor:
        futuros = {
            executor.submit(preparar_uno, pdf, config, seco=False, clave=clave): pdf
            for pdf in candidatos
        }
        for fut in as_completed(futuros):
            try:
                resultados.append(fut.result())
            except Exception as exc:  # noqa: BLE001
                pdf = futuros[fut]
                resultados.append({
                    "pdf": str(pdf),
                    "trabajo": str(ruta_trabajo_base(config) / nombre_trabajo(pdf)),
                    "destino": "",
                    "paginas": None,
                    "paginas_visuales": [],
                    "tablas": [],
                    "estrategia": "error",
                    "estrategia_ia": "error",
                    "estado": "error",
                    "intentos": 1,
                    "cobertura": None,
                    "error": str(exc),
                })
    return resultados


def _fusionar_en_fase2(items: list[dict], config: dict, *, escribir: bool = True) -> dict:
    """Fusiona resultados de preparacion en fase2.json bajo bloqueo."""
    if not escribir:
        fase2 = leer_fase2(config)
        fase2["fecha"] = datetime.now().isoformat(timespec="seconds")
        existentes = {str(it.get("pdf", "")).casefold(): it for it in fase2.get("pdfs", [])}
        for res in items:
            existentes[str(res.get("pdf", "")).casefold()] = res
        fase2["pdfs"] = list(existentes.values())
        return fase2
    with bloqueo_fase2(config):
        fase2 = leer_fase2(config)
        fase2["fecha"] = datetime.now().isoformat(timespec="seconds")
        existentes = {str(it.get("pdf", "")).casefold(): it for it in fase2.get("pdfs", [])}
        for res in items:
            existentes[str(res.get("pdf", "")).casefold()] = res
        fase2["pdfs"] = list(existentes.values())
        guardar_fase2(fase2, config)
        return fase2
