import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from preparar_local import Pagina, evaluar_paginas
from sincronizar import actualizar_estado_fase2, firma_pdf, guardar_firma, leer_config, leer_fase2


class TestCobertura(unittest.TestCase):
    def test_cifra_repetida_y_enlace_no_compensan_la_perdida(self):
        paginas = [Pagina(1, "Saldo 42 y saldo 42", []), Pagina(2, "Saldo 42", [])]
        md = "<!-- pág. 1 -->\nSaldo 42 y saldo [original](a.pdf#page=42)\n<!-- pág. 2 -->\nSaldo 42"
        detalle, extras = evaluar_paginas(paginas, md)
        self.assertEqual(detalle[0]["cifras_ausentes"], ["42"])
        self.assertEqual(detalle[1]["motivos"], [])
        self.assertEqual(extras, [])

    def test_desigualdad_invertida_y_notacion_equivalente(self):
        paginas = [Pagina(1, "x ≤ 5", []), Pagina(2, "x ≥ 5", [])]
        md = "<!-- pág. 1 -->\nx ≥ 5\n<!-- pág. 2 -->\nx >= 5"
        detalle, _ = evaluar_paginas(paginas, md)
        self.assertEqual(detalle[0]["operadores_ausentes"], ["≤"])
        self.assertEqual(detalle[1]["motivos"], [])

    def test_bloques_ausentes_duplicados_e_ilegibles(self):
        paginas = [Pagina(n, "Saldo", []) for n in (1, 2, 3, 4)]
        md = ("<!-- pág. 1 -->\nSaldo\n<!-- pág. 1 -->\nSaldo\n"
              "<!-- pág. 2 -->\nSaldo [ilegible]\n````text\n<!-- pág. 3 -->\n````\n"
              "<!-- REVISAR pág. 4 | motivos=tabla_o_columnas -->\nSaldo\n<!-- /REVISAR -->\n"
              "<!-- pág. 9 -->\nSaldo")
        detalle, extras = evaluar_paginas(paginas, md)
        self.assertEqual([p["motivos"] for p in detalle], [
            ["marcador_duplicado"], ["transcripcion_pendiente_o_ilegible"],
            ["pagina_sin_marcador"], ["transcripcion_pendiente_o_ilegible"],
        ])
        self.assertEqual(extras, [9])

    def test_fence_inline_no_deja_bloque_abierto(self):
        from preparar_local import separar_markdown

        md = "<!-- pág. 1 -->\nTexto con ```inline``` aqui\n<!-- pág. 2 -->\nSiguiente\n"
        bloques, duplicadas, pendientes = separar_markdown(md)
        self.assertEqual(duplicadas, set())
        self.assertEqual(pendientes, set())
        self.assertIn(1, bloques)
        self.assertIn(2, bloques)


class TestVerificacionExistente(unittest.TestCase):
    def test_conserva_los_parametros_de_cache_del_preparador(self):
        with tempfile.TemporaryDirectory() as tmp:
            trabajo = Path(tmp)
            pdf = trabajo / "Apuntes.pdf"
            pdf.touch()
            resumen = trabajo / "resumen.json"
            firma = {**firma_pdf(pdf), "version": 3, "dpi": 110, "ocr_lang": "spa"}
            resumen.write_text(json.dumps({"firma": firma}), encoding="utf-8")
            guardar_firma(pdf, trabajo)
            self.assertEqual(json.loads(resumen.read_text(encoding="utf-8"))["firma"], firma)

    def test_segunda_publicacion_sin_cobertura_no_repite_la_anterior(self):
        with tempfile.TemporaryDirectory() as tmp:
            pdf = Path(tmp) / "Apuntes.pdf"
            config = leer_config()
            config["trabajo"] = tmp
            actualizar_estado_fase2(pdf, config, estado="publicado", cobertura=99.6)
            actualizar_estado_fase2(pdf, config, estado="publicado")
            self.assertIsNone(leer_fase2(config)["pdfs"][0]["cobertura"])


@unittest.skipUnless(
    all(importlib.util.find_spec(nombre) is not None for nombre in ("pdfplumber", "reportlab", "PIL")),
    "La prueba con PDF real requiere pdfplumber, reportlab y Pillow",
)
class TestPdfLocal(unittest.TestCase):
    def ejecutar(self, *args):
        return subprocess.run(
            [sys.executable, str(Path(__file__).resolve().parents[1] / "preparar_local.py"),
             *map(str, args), "--json"], encoding="utf-8", capture_output=True,
        )

    def generar_pdf(self, ruta, clases):
        from PIL import Image, ImageDraw
        from reportlab.lib.utils import ImageReader
        from reportlab.pdfgen.canvas import Canvas

        canvas = Canvas(str(ruta))
        for clase in clases:
            if clase == "imagen":
                imagen = Image.new("RGB", (300, 140), "white")
                dibujo = ImageDraw.Draw(imagen)
                dibujo.rectangle((12, 35, 95, 95), outline="black", width=3)
                dibujo.text((29, 55), "ORIGEN", fill="black")
                dibujo.line((95, 65, 190, 65), fill="black", width=3)
                dibujo.polygon([(190, 65), (174, 58), (174, 72)], fill="black")
                dibujo.rectangle((190, 35, 285, 95), outline="black", width=3)
                dibujo.text((209, 55), "DESTINO", fill="black")
                canvas.drawImage(ImageReader(imagen), 90, 450, width=390, height=182)
            else:
                canvas.drawString(70, 740, "Los apuntes conservan el saldo de 42 euros.")
            if clase == "pie":
                canvas.line(70, 35, 525, 35)
                canvas.linkURL("https://example.com", (70, 12, 100, 24))
            canvas.showPage()
        canvas.save()

    def test_lote_textual_mixto_y_visual(self):
        casos = (
            (("texto", "pie", "texto"), "markdown", []),
            (("texto", "imagen", "texto"), "markdown_y_paginas", [2]),
            (("imagen", "imagen", "imagen"), "pdf", [1, 2, 3]),
        )
        with tempfile.TemporaryDirectory() as tmp:
            for clases, estrategia, paginas in casos:
                with self.subTest(estrategia=estrategia):
                    base = Path(tmp) / estrategia
                    base.mkdir()
                    pdf = base / "Apuntes # gestión.pdf"
                    md = base / "salida" / "Apuntes.md"
                    imagenes = base / "imagenes"
                    self.generar_pdf(pdf, clases)
                    cmd = self.ejecutar(pdf, "--salida", md, "--imagenes", imagenes)
                    self.assertEqual(cmd.returncode, 0, cmd.stderr)
                    informe = json.loads(cmd.stdout)
                    self.assertEqual(informe["estrategia"], estrategia)
                    self.assertEqual(informe["paginas_a_consultar"], paginas)
                    texto = md.read_text(encoding="utf-8")
                    self.assertEqual(len(list(imagenes.glob("*.png"))), len(paginas))
                    for n in paginas:
                        self.assertIn(f"../Apuntes%20%23%20gesti%C3%B3n.pdf#page={n}", texto)
                        img = imagenes / f"Apuntes # gestión-p{n:03d}.png"
                        self.assertEqual(img.read_bytes()[:8], b"\x89PNG\r\n\x1a\n")
                    self.assertEqual(self.ejecutar(pdf, "--salida", md).returncode, 0)
                    self.assertEqual(self.ejecutar(pdf, "--comprobar", md).returncode, bool(paginas))

    def test_existente_y_pdf_estropeado(self):
        with tempfile.TemporaryDirectory() as tmp:
            pdf, md = Path(tmp) / "Apuntes.pdf", Path(tmp) / "Apuntes.md"
            self.generar_pdf(pdf, ("texto", "texto"))
            original = "<!-- pág. 2 -->\nLos apuntes conservan el saldo de 42 euros.\n"
            md.write_text(original, encoding="utf-8")
            self.assertEqual(self.ejecutar(pdf, "--salida", md).returncode, 2)
            informe = self.ejecutar(pdf, "--comprobar", md)
            self.assertEqual(informe.returncode, 1)
            self.assertEqual(json.loads(informe.stdout)["paginas_a_consultar"], [1])
            self.assertEqual(md.read_text(encoding="utf-8"), original)
            pdf.write_bytes(b"PDF corrupto")
            informe = self.ejecutar(pdf, "--comprobar", md)
            self.assertEqual(informe.returncode, 2)
            self.assertNotIn("Traceback", informe.stderr)
