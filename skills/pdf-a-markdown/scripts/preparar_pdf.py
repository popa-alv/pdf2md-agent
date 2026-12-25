#!/usr/bin/env python3
"""
Prepara un PDF para convertirlo a Markdown (versión rápida).

Genera en la carpeta de trabajo:
  borrador.md          Markdown automático: las páginas de texto ya van convertidas y las visuales
                       llevan un bloque REVISAR (con el texto extraído) que hay que transcribir
  render/pagina-NNN.png  render solo de las páginas con diagramas, gráficos o imágenes con contenido
  texto_completo.txt   texto de todo el PDF (pdftotext -layout), páginas separadas por \\f
  plantilla.txt        líneas repetidas (cabeceras, pies, nº de página) omitidas del borrador
  resumen.json         diagnóstico, páginas a revisar y firma para la caché

Uso: python preparar_pdf.py documento.pdf carpeta_trabajo [--dpi 110] [--ocr-lang spa] [--workers N]
                           [--render-todas] [--render-tablas] [--extraer-imagenes] [--forzar]

Requiere poppler-utils. Opcionales: pymupdf (detección de diagramas ~20 veces más rápida),
pdfplumber (alternativa más lenta) y tesseract (PDFs sin capa de texto).
Si ya se preparó el mismo PDF con los mismos parámetros, reutiliza el resultado (--forzar lo regenera).
"""
import argparse, hashlib, json, os, re, shutil, subprocess, sys, tempfile, textwrap, time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

VERSION = 4
UMBRAL_GRAFICOS = 5    # nº mínimo de trazos/cajas por página para considerarla un diagrama
TAM_MIN_FORMA = 6      # pt: se ignoran viñetas y marcadores vectoriales más pequeños
PALABRAS_POCO_TEXTO = 15
PALABRAS_OCR_CON_TEXTO = 10
LIGATURAS = {"\ufb00": "ff", "\ufb01": "fi", "\ufb02": "fl", "\ufb03": "ffi", "\ufb04": "ffl",
             "\ufb05": "st", "\ufb06": "st", "\xad": "", "\xa0": " "}
VINETA = re.compile(r"^(\s*)([•▪■●◦‣∙·▫□○➢►▶–—\-*\uf000-\uf8ff])\s+(.*)$")
COD_ROTO = re.compile(r"\ufffd|\(cid:\d+\)")


def run(cmd, env=None):
    r = subprocess.run([str(c) for c in cmd], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", env=env)
    if r.returncode != 0:
        raise RuntimeError(f"Falló '{' '.join(map(str, cmd))}': {r.stderr.strip()}")
    return r.stdout


# ---------------------------------------------------------------- información básica

def info_pdf(pdf):
    """Nº de páginas y tamaño (ancho, alto) de cada una, en dos llamadas en total."""
    m = re.search(r"^Pages:\s+(\d+)", run(["pdfinfo", pdf]), re.M)
    if not m:
        raise RuntimeError("No se pudo leer el número de páginas")
    n = int(m.group(1))
    tam = {}
    try:
        s = run(["pdfinfo", "-f", "1", "-l", n, pdf])
        for a, w, h in re.findall(r"^Page\s+(\d+)\s+size:\s+([\d.]+) x ([\d.]+)", s, re.M):
            tam[int(a)] = (float(w), float(h))
    except RuntimeError:
        pass
    return n, tam


def tiene_texto(pdf):
    return any(l.strip() for l in run(["pdffonts", pdf]).splitlines()[2:])


def normalizar_ligaduras(texto):
    for k, v in LIGATURAS.items():
        texto = texto.replace(k, v)
    return texto


def textos_layout(pdf, n):
    """Una sola llamada a pdftotext para todo el PDF; las páginas vienen separadas por \\f."""
    s = normalizar_ligaduras(run(["pdftotext", "-layout", pdf, "-"]))
    paginas = s.split("\f")[:n]
    return paginas + [""] * (n - len(paginas))


def _listar_imagenes_pymupdf(pdf, n):
    import pymupdf
    imgs, vistos = [], set()
    digests = {}
    with pymupdf.open(str(pdf)) as doc:
        for idx, page in enumerate(doc, 1):
            area_pag = max(page.rect.width * page.rect.height, 1.0)
            for info in page.get_image_info(xrefs=True):
                xref = info.get("xref", 0)
                bbox = info.get("bbox")
                w_px = int(info.get("width") or 0)
                h_px = int(info.get("height") or 0)
                if xref and xref not in digests:
                    try:
                        extraida = doc.extract_image(xref)
                        digests[xref] = hashlib.sha1(extraida.get("image", b"")).hexdigest()
                    except Exception:
                        digests[xref] = f"xref-{xref}"
                objeto = digests.get(xref) if xref else f"inline-{w_px}x{h_px}-{info.get('bpc', 0)}"
                if (idx, objeto) in vistos:
                    continue
                vistos.add((idx, objeto))
                if bbox and len(bbox) == 4:
                    area_render = max(0.0, (bbox[2] - bbox[0]) * (bbox[3] - bbox[1]))
                else:
                    area_render = 0.0
                imgs.append({
                    "pagina": idx,
                    "num": len(imgs) + 1,
                    "ancho": w_px,
                    "alto": h_px,
                    "objeto": objeto,
                    "area_rel": area_render / area_pag,
                })
    apariciones = Counter(im["objeto"] for im in imgs)
    for im in imgs:
        grande = (im["ancho"] * im["alto"] >= 40_000) or (im["area_rel"] >= 0.02)
        no_repetida = apariciones[im["objeto"]] < max(3, 0.3 * n)
        im["relevante"] = bool(grande and no_repetida)
    return imgs


def listar_imagenes(pdf, n, backend=None):
    if backend == "pymupdf":
        try:
            return _listar_imagenes_pymupdf(pdf, n)
        except Exception:
            pass
    imgs, vistos = [], set()
    for linea in run(["pdfimages", "-list", pdf]).splitlines()[2:]:
        p = linea.split()
        if len(p) < 12 or p[2] in ("smask", "mask"):
            continue
        try:
            pagina, num, ancho, alto = int(p[0]), int(p[1]), int(p[3]), int(p[4])
        except ValueError:
            continue
        objeto = f"{p[10]}-{p[11]}"
        if (pagina, objeto) in vistos:
            continue
        vistos.add((pagina, objeto))
        imgs.append({"pagina": pagina, "num": num, "ancho": ancho, "alto": alto, "objeto": objeto})
    # las que se repiten en muchas páginas son logos o fondos
    apariciones = Counter(im["objeto"] for im in imgs)
    for im in imgs:
        im["relevante"] = im["ancho"] * im["alto"] >= 40_000 and apariciones[im["objeto"]] < max(3, 0.3 * n)
    return imgs


# ---------------------------------------------------------------- OCR

def ocr_pagina(pdf, p, lang, carpeta, env):
    base = carpeta / f"ocr-{p:03d}"
    run(["pdftoppm", "-png", "-gray", "-r", 300, "-f", p, "-l", p, "-singlefile", pdf, base])
    run(["tesseract", f"{base}.png", base, "-l", lang], env=env)
    txt_f = Path(f"{base}.txt")
    txt = normalizar_ligaduras(txt_f.read_text(encoding="utf-8", errors="replace"))
    Path(f"{base}.png").unlink(missing_ok=True)
    txt_f.unlink(missing_ok=True)
    return p, txt


# ---------------------------------------------------------------- diagramas vectoriales

def elegir_backend():
    try:
        import pymupdf  # noqa: F401
        return "pymupdf"
    except ImportError:
        pass
    try:
        import pdfplumber  # noqa: F401
        return "pdfplumber"
    except ImportError:
        return None


def _cuantizar(v, paso=4):
    return int(round(v / paso) * paso)


def _formas_pymupdf(pdf, paginas):
    import pymupdf
    res = {}
    anotaciones = set()
    with pymupdf.open(str(pdf)) as doc:
        for p in paginas:
            page = doc[p - 1]
            pw, ph = page.rect.width, page.rect.height
            area = max(pw * ph, 1.0)
            fs = []
            for d in page.get_drawings():
                if d.get("color") is None and d.get("fill") is None:
                    continue  # rectángulo o trazo invisible
                r = d["rect"]
                w, h = r.width, r.height
                items = d.get("items") or []
                if w < TAM_MIN_FORMA and h < TAM_MIN_FORMA:
                    continue  # viñeta o marcador diminuto
                if h <= 2 and w < 0.35 * pw:
                    continue  # subrayado corto o barra de fracción
                es_fondo_simple = (w * h >= 0.4 * area) and (len(items) <= 2)
                if es_fondo_simple:
                    continue  # fondo o marco de página simple (conserva diagramas compuestos)
                clave = (_cuantizar(r.x0), _cuantizar(r.y0), _cuantizar(r.x1), _cuantizar(r.y1))
                peso = max(1, min(len(items), 12)) if (w * h >= 0.4 * area and len(items) >= 4) else 1
                fs.extend([clave] * peso)
            res[p] = fs
            for annot in (page.annots() or []):
                try:
                    tipo = annot.type[1] if annot.type else ""
                except Exception:
                    tipo = ""
                if tipo and tipo != "Link":
                    anotaciones.add(p)
                    break
    return res, anotaciones


def _formas_pdfplumber(pdf, paginas):
    import pdfplumber
    res = {}
    with pdfplumber.open(str(pdf)) as doc:
        for p in paginas:
            page = doc.pages[p - 1]
            area = max(page.width * page.height, 1.0)
            fs = []
            for o in page.rects + page.curves + page.lines:
                w, h = o["x1"] - o["x0"], o["bottom"] - o["top"]
                if w * h >= 0.4 * area or (w < TAM_MIN_FORMA and h < TAM_MIN_FORMA):
                    continue
                if h <= 2 and w < 0.35 * page.width:
                    continue
                fs.append((_cuantizar(o["x0"]), _cuantizar(o["top"]), _cuantizar(o["x1"]), _cuantizar(o["bottom"])))
            res[p] = fs
            if hasattr(page, "flush_cache"):
                page.flush_cache()
    return res, set()


def detectar_graficos(pdf, n, ya_marcadas, backend):
    """Devuelve (paginas_con_graficos | None, paginas_con_anotaciones)."""
    if backend is None:
        return None, set()
    todas = list(range(1, n + 1))
    if backend == "pymupdf":
        analizar = todas
        formas, anotaciones = _formas_pymupdf(pdf, analizar)
    else:
        muestra = set(todas[::max(1, n // 8)][:8])
        analizar = sorted(muestra | (set(todas) - set(ya_marcadas)))
        formas, anotaciones = _formas_pdfplumber(pdf, analizar)
    repetidos = set()  # trazos que están en la mitad de las páginas son plantilla (bandas, logos)
    if len(analizar) >= 8:
        por_paridad = {0: [p for p in analizar if p % 2 == 0], 1: [p for p in analizar if p % 2 == 1]}
        for paridad, grupo in por_paridad.items():
            if len(grupo) >= 4:
                cuenta = Counter(f for p in grupo for f in set(formas[p]))
                repetidos |= {(paridad, f) for f, c in cuenta.items() if c >= 0.5 * len(grupo)}
        graficos = {
            p for p in analizar
            if sum(1 for f in formas[p] if (p % 2, f) not in repetidos) >= UMBRAL_GRAFICOS
        }
        return graficos, anotaciones
    if len(analizar) >= 4:
        cuenta = Counter(f for p in analizar for f in set(formas[p]))
        repetidos = {f for f, c in cuenta.items() if c >= 0.5 * len(analizar)}
    graficos = {p for p in analizar if sum(1 for f in formas[p] if f not in repetidos) >= UMBRAL_GRAFICOS}
    return graficos, anotaciones


# ---------------------------------------------------------------- texto → Markdown

NUM_FIN = re.compile(r"^(.*?)\s*(?:p[áa]g(?:ina)?\.?\s*)?(\d{1,4})(?:\s*(?:/|de)\s*\d{1,4})?\s*$", re.I)
NUM_INI = re.compile(r"^(\d{1,4})(?:\s*(?:/|de)\s*\d{1,4})?\s+(.+)$")


def claves_linea(l):
    """Formas en que una línea puede ser plantilla: texto exacto, o texto + nº de página al final/inicio."""
    t = re.sub(r"\s+", " ", l.strip())
    claves = [("T", t, None)]
    m = NUM_FIN.match(t)
    if m:
        claves.append(("F", m.group(1).strip(), int(m.group(2))))
    m = NUM_INI.match(t)
    if m:
        claves.append(("I", m.group(2).strip(), int(m.group(1))))
    return claves


def candidatas(ls):
    """(línea, es_la_última) de las 2 primeras y 2 últimas líneas con contenido."""
    pos = sorted(set(range(min(2, len(ls)))) | set(range(max(0, len(ls) - 2), len(ls))))
    return [(ls[i], i == len(ls) - 1) for i in pos]


def claves_validas(l, ultima, n_lineas):
    """Claves de plantilla posibles. Un número con texto delante («Ejercicio 4») solo vale como pie:
    última línea de una página con 3 o más líneas; si no, podría ser el título de una diapositiva."""
    return [(t, pref, num) for t, pref, num in claves_linea(l)
            if t == "T" or not pref or (ultima and n_lineas >= 3)]


def lineas_plantilla(textos):
    """Cabeceras y pies repetidos (y números de página). Una línea con número solo cuenta si el número
    sigue la numeración de página (desfase constante)."""
    n = len(textos)
    plantilla = {"T": set(), "N": {}}
    if n < 5:
        return plantilla
    cnt_t, cnt_n = Counter(), defaultdict(list)
    for p, t in enumerate(textos, 1):
        ls = [l for l in t.splitlines() if l.strip()]
        vistos = set()
        for l, ultima in candidatas(ls):
            for tipo, pref, num in claves_validas(l, ultima, len(ls)):
                if (tipo, pref) in vistos:
                    continue
                vistos.add((tipo, pref))
                if tipo == "T":
                    cnt_t[pref] += 1
                else:
                    cnt_n[(tipo, pref)].append(num - p)
    umbral = max(3, 0.6 * n)
    plantilla["T"] = {k for k, c in cnt_t.items() if c >= umbral and len(k) <= 120}
    for k, offs in cnt_n.items():
        if len(offs) >= umbral:
            desfase, c = Counter(offs).most_common(1)[0]
            if c >= 0.8 * len(offs):
                plantilla["N"][k] = desfase
    return plantilla


def describir_plantilla(plantilla):
    d = sorted(plantilla["T"])
    d += [f"{pref or '(solo número)'} + nº de página ({'final' if t == 'F' else 'inicio'})"
          for (t, pref) in sorted(plantilla["N"])]
    return d


def es_plantilla(l, plantilla, p, ultima, n_lineas):
    for tipo, pref, num in claves_validas(l, ultima, n_lineas):
        if tipo == "T":
            if pref in plantilla["T"]:
                return True
        elif plantilla["N"].get((tipo, pref)) == num - p:
            return True
    return False


def quitar_plantilla(texto, plantilla, p):
    ls = texto.splitlines()
    idx = [i for i, l in enumerate(ls) if l.strip()]
    cand = {i: (i == idx[-1]) for i in idx[:2] + idx[-2:]}
    out, omitidas = [], []
    for i, l in enumerate(ls):
        if i in cand and es_plantilla(l, plantilla, p, cand[i], len(idx)):
            omitidas.append(l.strip())
        else:
            out.append(l)
    return "\n".join(out), omitidas


def a_markdown(texto, titulo=False):
    """Texto de pdftotext -layout → Markdown: sin sangrías (evita bloques de código), viñetas
    normalizadas con su nivel y, en diapositivas, primera línea como encabezado."""
    comp, previo_blanco = [], True
    for l in (x.rstrip() for x in texto.splitlines()):
        if not l.strip():
            if not previo_blanco:
                comp.append("")
            previo_blanco = True
        else:
            comp.append(l)
            previo_blanco = False
    while comp and not comp[-1]:
        comp.pop()
    sangrias = sorted({len(m.group(1)) for l in comp if (m := VINETA.match(l))})
    grupos = []
    for s in sangrias:
        if grupos and s - grupos[-1][-1] <= 2:
            grupos[-1].append(s)
        else:
            grupos.append([s])
    nivel = {s: min(i, 3) for i, g in enumerate(grupos) for s in g}
    out = []
    for l in comp:
        m = VINETA.match(l)
        out.append("  " * nivel[len(m.group(1))] + "- " + m.group(3) if m else l.strip())
    es_v = lambda x: x.lstrip().startswith("- ")
    compacto = []
    for i, l in enumerate(out):
        if not l and compacto and es_v(compacto[-1]):
            sig = next((x for x in out[i + 1:] if x), "")
            if es_v(sig):
                continue
        compacto.append(l)
    out = compacto
    if titulo:
        for i, l in enumerate(out):
            if l:
                if not l.startswith("- ") and len(l) <= 120:
                    out[i] = "## " + l
                break
    return "\n".join(out)


def parece_tabla(texto):
    ls = [l for l in texto.splitlines() if l.strip()]
    if len(ls) < 3:
        return False
    huecos = 0
    for l in ls:
        m = VINETA.match(l)
        s = m.group(3) if m else l.strip()
        if re.search(r"\S {3,}\S", s):
            huecos += 1
    return huecos >= 3 and huecos >= 0.25 * len(ls)


def bloque_revisar(p, motivos, render, diapo, texto):
    cuerpo = textwrap.dedent(texto).strip("\n")
    cuerpo = re.sub(r"\n{3,}", "\n\n", "\n".join(l.rstrip() for l in cuerpo.splitlines()))
    max_ticks = max((len(m.group(0)) for m in re.finditer(r"`+", cuerpo)), default=0)
    cerca = "`" * max(4, max_ticks + 1)
    destino = f"render/pagina-{p:03d}.png" if render else "sin render (genéralo si dudas)"
    return (f"<!-- REVISAR pág. {p} | motivos={','.join(motivos)} | {destino} | diapo={int(diapo)} -->\n"
            f"{cerca}text\n{cuerpo}\n{cerca}\n<!-- /REVISAR -->")


# ---------------------------------------------------------------- render

def trozos(paginas, maximo=8):
    res = []
    for p in paginas:
        if res and p == res[-1][-1] + 1 and len(res[-1]) < maximo:
            res[-1].append(p)
        else:
            res.append([p])
    return res


def render_trozo(pdf, trozo, carpeta, dpi, gris=False):
    a, b = trozo[0], trozo[-1]
    prefijo = carpeta / f"_r{a:03d}"
    cmd = ["pdftoppm", "-png"]
    if gris:
        cmd.append("-gray")
    cmd += ["-r", dpi, "-f", a, "-l", b, pdf, prefijo]
    run(cmd)
    for f in carpeta.glob(f"_r{a:03d}-*.png"):
        p = int(re.search(r"-(\d+)\.png$", f.name).group(1))
        os.replace(f, carpeta / f"pagina-{p:03d}.png")


def render_pymupdf(pdf, paginas, carpeta, dpi, paginas_gris=None):
    """Render en el mismo proceso: sin lanzar un pdftoppm por página ni releer el PDF cada vez."""
    import pymupdf
    gris_set = set(paginas_gris or ())
    with pymupdf.open(str(pdf)) as doc:
        for p in paginas:
            if p in gris_set:
                pix = doc[p - 1].get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY)
            else:
                pix = doc[p - 1].get_pixmap(dpi=dpi)
            pix.save(str(carpeta / f"pagina-{p:03d}.png"))


def renderizar(pdf, paginas, carpeta, dpi, workers, backend, paginas_gris=None):
    if not paginas:
        return
    gris_set = set(paginas_gris or ())
    if backend == "pymupdf":
        try:
            render_pymupdf(pdf, paginas, carpeta, dpi, paginas_gris=gris_set)
            return
        except Exception as e:  # si falla, pdftoppm como alternativa
            print(f"AVISO: render con pymupdf falló ({e}); uso pdftoppm.")
    solo_gris = [p for p in paginas if p in gris_set]
    color = [p for p in paginas if p not in gris_set]
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = [ex.submit(render_trozo, pdf, t, carpeta, dpi, True) for t in trozos(solo_gris)]
        futs += [ex.submit(render_trozo, pdf, t, carpeta, dpi, False) for t in trozos(color)]
        for f in futs:
            f.result()


def _escribir_atomico(ruta: Path, contenido: str):
    ruta.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="\n", dir=ruta.parent, delete=False, suffix=".tmp"
        ) as f:
            f.write(contenido)
            f.flush()
            tmp_path = Path(f.name)
        os.replace(tmp_path, ruta)
    except Exception:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)
        raise


# ---------------------------------------------------------------- principal

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pdf")
    ap.add_argument("carpeta_trabajo")
    ap.add_argument("--dpi", type=int, default=110)
    ap.add_argument("--ocr-lang", default="spa")
    ap.add_argument("--workers", type=int, default=max(1, min(4, (os.cpu_count() or 2) // 2)),
                    help="procesos de poppler/tesseract en paralelo")
    ap.add_argument("--render-todas", action="store_true", help="renderizar y marcar todas las páginas")
    ap.add_argument("--render-tablas", action="store_true", help="renderizar también las páginas con tablas o columnas")
    ap.add_argument("--extraer-imagenes", action="store_true", help="guardar las imágenes incrustadas con contenido")
    ap.add_argument("--sin-plantilla", action="store_true", help="no omitir cabeceras ni pies repetidos")
    ap.add_argument("--forzar", action="store_true", help="ignorar la caché y regenerar")
    args = ap.parse_args()

    t0 = time.perf_counter()
    pdf = Path(args.pdf)
    if not pdf.exists():
        sys.exit(f"No existe el archivo: {pdf}")
    carpeta = Path(args.carpeta_trabajo)
    carpeta.mkdir(parents=True, exist_ok=True)
    backend = elegir_backend()
    tesseract_ok = shutil.which("tesseract") is not None
    st = pdf.stat()
    firma = {"version": VERSION, "tam": st.st_size, "mtime": int(st.st_mtime), "dpi": args.dpi,
             "ocr_lang": args.ocr_lang, "render_todas": args.render_todas,
             "render_tablas": args.render_tablas, "extraer_imagenes": args.extraer_imagenes,
             "sin_plantilla": args.sin_plantilla, "backend": backend, "tesseract_ok": tesseract_ok}

    f_resumen, f_borrador = carpeta / "resumen.json", carpeta / "borrador.md"
    if f_resumen.exists() and f_borrador.exists() and not args.forzar:
        try:
            previo = json.loads(f_resumen.read_text(encoding="utf-8"))
            if previo.get("firma") == firma:
                print(f"[caché] {pdf.name} ya estaba preparado (usa --forzar para regenerar)")
                print(f"PDF: {pdf.name} | páginas: {previo['paginas']}")
                print(f"Páginas a revisar visualmente ({len(previo['paginas_a_revisar_visualmente'])}): "
                      f"{previo['paginas_a_revisar_visualmente']}")
                print(f"Páginas con tablas o columnas (sin render): {previo['paginas_tabla']}")
                return
        except (ValueError, KeyError):
            pass
    if f_borrador.exists():  # no machacar retoques manuales
        os.replace(f_borrador, carpeta / "borrador.bak.md")

    render_dir = carpeta / "render"
    shutil.rmtree(render_dir, ignore_errors=True)
    render_dir.mkdir(parents=True, exist_ok=True)

    n, tam = info_pdf(pdf)
    con_texto = tiene_texto(pdf)
    textos = textos_layout(pdf, n) if con_texto else [""] * n
    imgs = listar_imagenes(pdf, n, backend=backend)
    relevantes = Counter(im["pagina"] for im in imgs if im["relevante"])
    palabras = [len(t.split()) for t in textos]

    # OCR solo donde hace falta: todo el PDF si no tiene capa de texto; si la tiene, páginas con poco texto e imagen
    ocr_pags = (
        list(range(1, n + 1))
        if not con_texto
        else [p for p in range(1, n + 1) if palabras[p - 1] <= PALABRAS_OCR_CON_TEXTO and relevantes[p]]
    )
    if ocr_pags and tesseract_ok:
        env = dict(os.environ)
        if args.workers > 1:
            env["OMP_THREAD_LIMIT"] = "1"  # evita que cada tesseract use todos los núcleos
        with ThreadPoolExecutor(max_workers=args.workers) as ex:
            for p, txt in ex.map(lambda q: ocr_pagina(pdf, q, args.ocr_lang, carpeta, env), ocr_pags):
                textos[p - 1] = txt
        palabras = [len(t.split()) for t in textos]
    elif ocr_pags:
        print("AVISO: hay páginas sin capa de texto y no hay tesseract: solo se podrán leer en el render.")

    ya = set(relevantes)
    if backend is None:  # sin detector de diagramas: señal de poco texto como alternativa
        ya |= {p for p in range(1, n + 1) if palabras[p - 1] < PALABRAS_POCO_TEXTO}
    graficos, anotaciones = detectar_graficos(pdf, n, ya, backend)

    plantilla = {"T": set(), "N": {}} if args.sin_plantilla else lineas_plantilla(textos)
    omitidas_total = []
    paginas, necesitan_render, tablas, paginas_gris = [], [], [], []
    partes = [f"# {pdf.stem}\n"]
    for p in range(1, n + 1):
        motivos = []
        if not con_texto or p in ocr_pags:
            motivos.append("escaneada")
        if relevantes[p]:
            motivos.append("imagen")
        if graficos and p in graficos:
            motivos.append("grafico")
        if COD_ROTO.search(textos[p - 1]):
            motivos.append("caracteres_sin_decodificar")
        if p in anotaciones:
            motivos.append("anotaciones")
        if backend is None and palabras[p - 1] < PALABRAS_POCO_TEXTO and "escaneada" not in motivos:
            motivos.append("poco_texto")
        if args.render_todas and not motivos:
            motivos.append("forzada")
        render = bool(motivos)
        texto, omitidas = quitar_plantilla(textos[p - 1], plantilla, p)
        omitidas_total += omitidas
        es_tabla = parece_tabla(texto)
        if es_tabla and not motivos:
            motivos.append("tabla_o_columnas")
            tablas.append(p)
            render = args.render_tablas
        w, h = tam.get(p, (0, 0))
        diapo = w > 1.1 * h > 0
        if render:
            necesitan_render.append(p)
            if motivos == ["escaneada"]:
                paginas_gris.append(p)
        if motivos:
            partes.append(bloque_revisar(p, motivos, render, diapo, texto))
        else:
            partes.append(f"<!-- pág. {p} -->\n{a_markdown(texto, titulo=diapo)}".rstrip())
        paginas.append({"pagina": p, "palabras": palabras[p - 1], "motivos": motivos})

    renderizar(pdf, necesitan_render, render_dir, args.dpi, args.workers, backend, paginas_gris=paginas_gris)

    guardadas = 0
    if args.extraer_imagenes and any(im["relevante"] for im in imgs):
        tmp = carpeta / "tmp"
        tmp.mkdir(exist_ok=True)
        (carpeta / "imagenes").mkdir(exist_ok=True)
        run(["pdfimages", "-p", "-png", pdf, tmp / "img"])
        for im in imgs:
            origen = tmp / f"img-{im['pagina']:03d}-{im['num']:03d}.png"
            if im["relevante"] and origen.exists():
                shutil.copy(origen, carpeta / "imagenes" / f"pagina-{im['pagina']:03d}-img-{im['num']:02d}.png")
                guardadas += 1
        shutil.rmtree(tmp, ignore_errors=True)

    _escribir_atomico(carpeta / "borrador.md", "\n\n".join(partes) + "\n")
    _escribir_atomico(carpeta / "texto_completo.txt", "\f".join(textos))
    _escribir_atomico(carpeta / "plantilla.txt", "\n".join(omitidas_total) + ("\n" if omitidas_total else ""))
    resumen = {
        "pdf": pdf.name, "paginas": n, "capa_de_texto": con_texto,
        "deteccion_graficos_vectoriales": backend,
        "paginas_a_revisar_visualmente": necesitan_render,
        "paginas_tabla": tablas, "paginas_ocr": ocr_pags if tesseract_ok else [],
        "plantilla_omitida": describir_plantilla(plantilla),
        "imagenes_guardadas": guardadas, "segundos": round(time.perf_counter() - t0, 1),
        "firma": firma, "detalle_paginas": paginas,
    }
    _escribir_atomico(carpeta / "resumen.json", json.dumps(resumen, ensure_ascii=False, indent=1))

    print(f"PDF: {pdf.name} | páginas: {n} | capa de texto: {'sí' if con_texto else 'no'} | "
          f"detección de diagramas: {backend or 'no'} | {resumen['segundos']} s")
    print(f"Páginas a revisar visualmente ({len(necesitan_render)}): {necesitan_render}")
    print(f"Páginas con tablas o columnas (sin render): {tablas}")
    if omitidas_total:
        print(f"Cabeceras/pies omitidos del borrador ({len(omitidas_total)} líneas): {describir_plantilla(plantilla)[:4]} "
              "-> si alguno es contenido real, repite con --sin-plantilla --forzar")
    if backend is None:
        print("AVISO: sin pymupdf ni pdfplumber; los diagramas vectoriales no se detectan "
              "(se renderizan las páginas con poco texto). Recomendado: python -m pip install pymupdf")
    elif backend == "pdfplumber":
        print("Consejo: python -m pip install pymupdf acelera mucho la detección de diagramas.")


if __name__ == "__main__":
    main()
