# -*- coding: utf-8 -*-
"""Pruebas unitarias para preparar_pdf.py con PDFs sintéticos en carpeta temporal."""
from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = RAIZ / "skills" / "pdf-a-markdown" / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import preparar_pdf  # noqa: E402


class TestPrepararPdfHelpers(unittest.TestCase):
    def test_bloque_revisar_cerca_dinamica(self) -> None:
        txt = "Ejemplo:\n````text\ncontenido\n````\nfin"
        bloque = preparar_pdf.bloque_revisar(3, ["grafico"], True, False, txt)
        self.assertIn("`````text", bloque)
        self.assertTrue(bloque.endswith("`````\n<!-- /REVISAR -->"))


@unittest.skipUnless(
    importlib.util.find_spec("pymupdf") is not None and shutil.which("pdftotext") is not None,
    "Requiere pymupdf y pdftotext",
)
class TestPrepararPdfIntegracion(unittest.TestCase):
    def test_texto_tabla_y_diagrama_compuesto(self) -> None:
        import pymupdf

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            pdf = base / "sintetico.pdf"
            trabajo = base / "trabajo"

            doc = pymupdf.open()
            # Página 1: solo texto español
            p1 = doc.new_page()
            p1.insert_text((72, 72), "Introducción a la teoría económica y cálculo de costes.")

            # Página 2: tabla con columnas alineadas
            p2 = doc.new_page()
            for idx, fila in enumerate([
                "Concepto         2024       2025",
                "Ingresos          100        120",
                "Costes             60         65",
                "Beneficio          40         55",
            ]):
                p2.insert_text((72, 72 + idx * 18), fila, fontname="cour")

            # Página 3: diagrama vectorial compuesto grande (>= 0.4 * area)
            p3 = doc.new_page()
            sh = p3.new_shape()
            sh.draw_rect(pymupdf.Rect(30, 40, 560, 740))
            sh.draw_line(pymupdf.Point(50, 100), pymupdf.Point(520, 100))
            sh.draw_line(pymupdf.Point(50, 200), pymupdf.Point(520, 200))
            sh.draw_line(pymupdf.Point(150, 80), pymupdf.Point(150, 500))
            sh.draw_line(pymupdf.Point(350, 80), pymupdf.Point(350, 500))
            sh.draw_rect(pymupdf.Rect(160, 120, 340, 180))
            sh.finish(color=(0, 0, 0), width=1.5)
            sh.commit()
            p3.insert_text((175, 155), "Bloque central")

            doc.save(str(pdf))
            doc.close()

            res = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "preparar_pdf.py"), str(pdf), str(trabajo)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
            )
            self.assertEqual(res.returncode, 0, msg=res.stdout + res.stderr)
            resumen = json.loads((trabajo / "resumen.json").read_text(encoding="utf-8"))
            self.assertEqual(resumen["paginas"], 3)
            self.assertTrue(resumen["capa_de_texto"])
            self.assertIn(2, resumen["paginas_tabla"])
            self.assertIn(3, resumen["paginas_a_revisar_visualmente"])
            self.assertTrue((trabajo / "render" / "pagina-003.png").is_file())


if __name__ == "__main__":
    unittest.main()
