# -*- coding: utf-8 -*-
"""Configuracion, rutas, E/S atomica y utilidades base de pdf2md."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata
from datetime import datetime
from fnmatch import fnmatch
from pathlib import Path

AQUI = Path(__file__).resolve().parent.parent
CONFIG_POR_DEFECTO = AQUI / "config.json"

# Atributos de Windows: un PDF de OneDrive puede estar solo en la nube.
ATTR_OFFLINE = 0x00001000
ATTR_RECALL_ON_OPEN = 0x00040000
ATTR_RECALL_ON_DATA_ACCESS = 0x00400000
MASCARA_OFFLINE = ATTR_OFFLINE | ATTR_RECALL_ON_OPEN | ATTR_RECALL_ON_DATA_ACCESS

MARCADOR_REVISAR = re.compile(r"<!--\s*REVISAR\b")
MAX_LECTURA_MD = 5 * 1024 * 1024

# Estados que requieren acción, en el orden en que se presentan.
# OFFLINE va al final: no se resuelve convirtiendo, hay que descargar el PDF antes.
# No existe estado "PDF más nuevo que su .md": si el `.md` homónimo ya existe, se
# considera al día aunque el PDF tenga fecha posterior (a menudo el PDF se genera
# a partir del `.md` y reconvertir destruiría el trabajo).
ORDEN_ESTADOS = ["SIN_CARPETA", "FALTA", "REVISAR", "ERROR", "CIFRADO", "OFFLINE"]
TITULO_ESTADO = {
    "SIN_CARPETA": "CARPETAS SIN MARKDOWN AI (se crearía al convertir)",
    "FALTA": "PENDIENTES DE CONVERTIR",
    "OFFLINE": "NO DESCARGADOS (OneDrive)",
    "REVISAR": "CON BLOQUES REVISAR SIN TRANSCRIBIR",
    "CIFRADO": "CIFRADOS",
    "ERROR": "ERRORES DE LECTURA",
}
# Estados que `--pendientes --ejecutar` y `--preparar` pueden resolver por sí solos.
COLABLE = {"SIN_CARPETA", "FALTA"}

MOTIVO_REFERENCIA_DEFECTO = "Contenido eminentemente visual (diagramas/gráficos)"

CONFIG_POR_DEFECTO_DATOS = {
    "raices": {},
    "carpeta_markdown": r"^\s*markdown[\s_-]*(ai|ia)\s*$",
    "nombre_markdown_nuevo": "Markdown AI",
    "cola": "pendientes.txt",
    "profundidad_max": 8,
    "ignorar": ["~$*", "*.partial", "*.crdownload", "*.tmp"],
    "informes": r"%LOCALAPPDATA%\pdf2md\informes",
    "trabajo": r"%LOCALAPPDATA%\pdf2md\trabajo",
    "conversion": {
        "modelo_visual": "opencode/nemotron-3.5-super-vl-free",
        "bloques_paginas": 40,
        "sobrescribir_con_bak": True,
        "preparar_en_paralelo": 2,
    },
}


# --------------------------------------------------------------------------- #
# Utilidades
# --------------------------------------------------------------------------- #
def normalizar(nombre: str) -> str:
    """Clave de comparacion: NFC + casefold (Windows no distingue mayusculas)."""
    return unicodedata.normalize("NFC", nombre).casefold()


def es_offline(ruta: Path) -> bool:
    """True si el archivo es un placeholder de OneDrive (no descargado).

    Usa lstat para no seguir symlinks. Si el archivo no existe devuelve False
    (permite validar destinos aun no creados). Ante otros errores de E/S en
    una ruta existente, devuelve True por seguridad para no forzar descargas.
    """
    try:
        atributos = os.lstat(ruta).st_file_attributes
    except (FileNotFoundError, NotADirectoryError, AttributeError):
        return False
    except OSError:
        return True
    return bool(atributos & MASCARA_OFFLINE)


def escribir_atomico(destino: Path, contenido: str, *, bak: bool = False) -> None:
    """Escribe contenido UTF-8 de forma atomica en destino (opcionalmente con .bak)."""
    destino.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="\n",
            dir=destino.parent,
            delete=False,
            suffix=".tmp",
        ) as fh:
            fh.write(contenido)
            fh.flush()
            tmp_path = Path(fh.name)
        if bak and destino.exists():
            shutil.copy2(destino, destino.with_name(destino.name + ".bak"))
        os.replace(tmp_path, destino)
    except Exception:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
        raise


def apartar_corrupto(ruta: Path, motivo: str = "") -> Path | None:
    """Aparta un JSON corrupto sin perderlo y avisa en stderr."""
    if not ruta.is_file():
        return None
    sello = datetime.now().strftime("%Y%m%d-%H%M%S")
    destino = ruta.with_name(f"{ruta.name}.corrupt-{sello}")
    idx = 1
    while destino.exists():
        destino = ruta.with_name(f"{ruta.name}.corrupt-{sello}-{idx}")
        idx += 1
    try:
        os.replace(ruta, destino)
    except OSError:
        try:
            shutil.copy2(ruta, destino)
        except OSError:
            destino = None
    detalle = f" ({motivo})" if motivo else ""
    if destino is not None:
        print(f"AVISO: archivo corrupto apartado en {destino}{detalle}", file=sys.stderr)
    else:
        print(f"AVISO: archivo corrupto en {ruta}{detalle}", file=sys.stderr)
    return destino



def resolver_hook(nombre: str, defecto):
    """Permite que mock.patch("sincronizar.<nombre>", ...) surta efecto en submodulos."""
    mod = sys.modules.get("sincronizar")
    if mod is not None:
        valor = getattr(mod, nombre, None)
        if valor is not None and valor is not defecto:
            return valor
    return defecto


def leer_config(ruta: Path | None = None) -> dict:
    ruta = ruta or CONFIG_POR_DEFECTO
    datos = json.loads(json.dumps(CONFIG_POR_DEFECTO_DATOS))  # copia profunda
    if ruta.is_file():
        with ruta.open("r", encoding="utf-8") as fh:
            cargado = json.load(fh)
        for clave, valor in cargado.items():
            if isinstance(valor, dict) and isinstance(datos.get(clave), dict):
                datos[clave].update(valor)
            else:
                datos[clave] = valor
    conv = datos.setdefault("conversion", {})
    try:
        bp = int(conv.get("bloques_paginas", 40))
    except (TypeError, ValueError):
        bp = 40
    conv["bloques_paginas"] = bp if bp >= 1 else 40
    return datos


def compilar_patron(patron: str) -> re.Pattern:
    return re.compile(patron, re.IGNORECASE)


def expandir(texto: str) -> Path:
    return Path(os.path.expandvars(os.path.expanduser(texto)))


def resolver_skill(config: dict | None = None) -> Path:
    """Resolucion dinamica de la carpeta de la skill de conversion.

    Orden: PDF2MD_SKILL > config["skill_pdf"] > skills/pdf-a-markdown del repo
    > copia instalada de OpenCode. El orden importa: el repo es la copia
    canonica y los agentes la enlazan desde sus carpetas de skills.
    """
    if "PDF2MD_SKILL" in os.environ:
        return expandir(os.environ["PDF2MD_SKILL"])
    if config and "skill_pdf" in config:
        return expandir(config["skill_pdf"])
    local = AQUI / "skills" / "pdf-a-markdown"
    if (local / "scripts" / "preparar_pdf.py").is_file():
        return local
    return expandir(r"%USERPROFILE%\.config\opencode\skills\pdf-a-markdown")


def ruta_trabajo_base(config: dict | None = None) -> Path:
    """Carpeta base de trabajo configurable (%LOCALAPPDATA%\\pdf2md\\trabajo por defecto)."""
    if config and "trabajo" in config:
        return expandir(config["trabajo"])
    return expandir(r"%LOCALAPPDATA%\pdf2md\trabajo")


SKILL_PDF = resolver_skill()
TRABAJO_BASE = ruta_trabajo_base()
RE_PAGINA_REVISAR = re.compile(r"<!--\s*REVISAR\s+pág\.\s*(\d+)")


def ignorado(nombre: str, patrones: list[str]) -> bool:
    return any(fnmatch(nombre, p) for p in patrones)


def mtime(ruta: Path) -> float:
    try:
        return ruta.stat().st_mtime
    except OSError:
        return 0.0


def leer_marcador(md: Path) -> bool:
    """True si el .md conserva algun bloque REVISAR sin transcribir."""
    try:
        with md.open("r", encoding="utf-8", errors="replace") as fh:
            return bool(MARCADOR_REVISAR.search(fh.read(MAX_LECTURA_MD)))
    except OSError:
        return False


def sondear_pdf(ruta: Path) -> tuple[int | None, bool, str]:
    """Devuelve (paginas, cifrado, error). Nunca lanza excepcion."""
    try:
        import pymupdf as fitz
    except Exception:  # noqa: BLE001
        try:
            import fitz  # PyMuPDF < 2.0
        except Exception:  # noqa: BLE001
            fitz = None

    if fitz is not None:
        try:
            with fitz.open(str(ruta)) as doc:
                if getattr(doc, "needs_pass", False):
                    return None, True, ""
                return int(doc.page_count), False, ""
        except Exception as exc:  # noqa: BLE001
            return None, False, f"{type(exc).__name__}: {exc}"[:200]

    exe = shutil.which("pdfinfo")
    if not exe:
        return None, False, "sin PyMuPDF ni pdfinfo"
    try:
        salida = subprocess.run(
            [exe, str(ruta)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
        )
    except Exception as exc:  # noqa: BLE001
        return None, False, f"pdfinfo: {exc}"[:200]
    if salida.returncode != 0:
        return None, False, (salida.stderr or "pdfinfo fallo").strip()[:200]

    paginas = None
    cifrado = False
    for linea in salida.stdout.splitlines():
        if linea.startswith("Pages:"):
            coincidencia = re.search(r"(\d+)", linea)
            paginas = int(coincidencia.group(1)) if coincidencia else None
        elif linea.lower().startswith("encrypted:") and "yes" in linea.lower():
            cifrado = True
    return paginas, cifrado, ""


def sin_acentos(texto: str) -> str:
    descompuesto = unicodedata.normalize("NFD", texto)
    return "".join(c for c in descompuesto if unicodedata.category(c) != "Mn")


def nombre_trabajo(pdf: Path) -> str:
    """Carpeta de trabajo estable y unica: nombre + hash del padre.

    Evita que `Tarea 0.pdf` de dos asignaturas comparta cache.
    """
    limpio = re.sub(r'[<>:"/\\|?*]+', "_", pdf.stem).strip(" .")[:60] or "pdf"
    sello = hashlib.sha1(str(pdf.parent).encode("utf-8")).hexdigest()[:8]
    return f"{limpio}-{sello}"


def correr(cmd: list[str], timeout: int = 3600) -> tuple[int, str, str]:
    entorno = dict(os.environ, PYTHONIOENCODING="utf-8")
    try:
        proceso = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=entorno,
        )
    except subprocess.TimeoutExpired:
        return 124, "", f"timeout tras {timeout}s"
    except Exception as exc:  # noqa: BLE001
        return 125, "", f"{type(exc).__name__}: {exc}"
    return proceso.returncode, proceso.stdout or "", proceso.stderr or ""

