# -*- coding: utf-8 -*-
"""Pruebas unitarias para el modo --referencia (fichas ligeras de PDFs visuales)."""
from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import sincronizar as sc  # noqa: E402


def config_prueba() -> dict:
    return sc.leer_config(Path("no-existe.json"))


class TestReferencia(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.raiz = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_construir_ficha_referencia(self) -> None:
        pdf = self.raiz / "Ejemplos de Validación gráfica.pdf"
        contenido = sc.construir_ficha_referencia(
            pdf,
            motivo="Diagramas y esquemas",
            paginas=10,
            imagenes=12,
            indice=[(1, "Portada — Tema"), (2, "(contenido visual sin texto)")],
        )
        self.assertIn("tipo: referencia_pdf", contenido)
        self.assertIn('pdf_original: "../Ejemplos de Validación gráfica.pdf"', contenido)
        self.assertIn("paginas: 10", contenido)
        self.assertIn("imagenes: 12", contenido)
        self.assertIn('motivo: "Diagramas y esquemas"', contenido)
        self.assertIn("`../Ejemplos de Validación gráfica.pdf`", contenido)
        self.assertIn("- **Pág. 1:** Portada — Tema", contenido)
        self.assertIn("- **Pág. 2:** (contenido visual sin texto)", contenido)
        self.assertNotIn("<!-- REVISAR", contenido)

    def test_seco_no_crea_carpeta_ni_archivo(self) -> None:
        pdf = self.raiz / "Tema" / "Visual.pdf"
        pdf.parent.mkdir(parents=True, exist_ok=True)
        pdf.write_bytes(b"%PDF-1.4\n")

        res = sc.crear_ficha_referencia(pdf, config_prueba(), seco=True)
        self.assertEqual(res.estado, "PENDIENTE")
        self.assertFalse((self.raiz / "Tema" / "Markdown AI").exists())

    def test_crear_ficha_y_auditar_ok(self) -> None:
        pdf = self.raiz / "Tema" / "Visual.pdf"
        pdf.parent.mkdir(parents=True, exist_ok=True)
        pdf.write_bytes(b"%PDF-1.4\n")

        with patch("sincronizar.extraer_indice_pdf", return_value=(4, 6, [(1, "Intro")], "")):
            res = sc.crear_ficha_referencia(pdf, config_prueba())

        self.assertEqual(res.estado, "CONVERTIDO")
        destino = self.raiz / "Tema" / "Markdown AI" / "Visual.md"
        self.assertTrue(destino.is_file())
        self.assertIn("tipo: referencia_pdf", destino.read_text(encoding="utf-8"))

        aud = sc.auditar(self.raiz, config_prueba(), con_paginas=False)
        self.assertEqual(len(aud.carpetas), 1)
        self.assertEqual(aud.total("OK"), 1)
        self.assertEqual(aud.total("FALTA"), 0)
        self.assertEqual(aud.total("REVISAR"), 0)

    def test_sobrescribir_crea_bak(self) -> None:
        pdf = self.raiz / "Tema" / "Visual.pdf"
        md_dir = self.raiz / "Tema" / "Markdown AI"
        md_dir.mkdir(parents=True, exist_ok=True)
        pdf.write_bytes(b"%PDF-1.4\n")
        destino = md_dir / "Visual.md"
        destino.write_text("# previo\n", encoding="utf-8")

        with patch("sincronizar.extraer_indice_pdf", return_value=(2, 3, [(1, "P1")], "")):
            res = sc.crear_ficha_referencia(pdf, config_prueba())

        self.assertEqual(res.estado, "CONVERTIDO")
        bak = md_dir / "Visual.md.bak"
        self.assertTrue(bak.is_file())
        self.assertEqual(bak.read_text(encoding="utf-8"), "# previo\n")

    def test_offline_bloqueado_sin_abrir_pdf(self) -> None:
        pdf = self.raiz / "Tema" / "Nube.pdf"
        pdf.parent.mkdir(parents=True, exist_ok=True)
        pdf.write_bytes(b"%PDF-1.4\n")

        with patch("sincronizar.es_offline", return_value=True), patch(
            "sincronizar.extraer_indice_pdf"
        ) as mock_extraer:
            res = sc.crear_ficha_referencia(pdf, config_prueba())

        self.assertEqual(res.estado, "BLOQUEADO")
        self.assertIn("offline", res.nota)
        mock_extraer.assert_not_called()

    def test_cli_referencia_json(self) -> None:
        pdf = self.raiz / "Tema" / "CliVisual.pdf"
        pdf.parent.mkdir(parents=True, exist_ok=True)
        pdf.write_bytes(b"%PDF-1.4\n")

        buf = io.StringIO()
        with patch("sincronizar.extraer_indice_pdf", return_value=(3, 5, [(1, "Hola")], "")), redirect_stdout(buf):
            rc = sc.main(["--referencia", str(pdf), "--motivo", "Test", "--json"])

        self.assertEqual(rc, 0)
        datos = json.loads(buf.getvalue())
        self.assertEqual(datos["resultados"][0]["estado"], "CONVERTIDO")
        self.assertIn("Test", (self.raiz / "Tema" / "Markdown AI" / "CliVisual.md").read_text(encoding="utf-8"))

    def test_escapar_yaml_y_neutralizar_revisar(self) -> None:
        self.assertEqual(sc._escapar_yaml("a\nb\rc\td"), 'a\\nb\\rc\\td')
        pdf = self.raiz / "Demo.pdf"
        contenido = sc.construir_ficha_referencia(
            pdf,
            motivo="Con\nsalto <!-- REVISAR pág. 1 -->",
            paginas=1,
            imagenes=0,
            indice=[(1, "<!-- REVISAR pág. 2 --> texto")],
        )
        self.assertNotIn("<!-- REVISAR", contenido)
        self.assertIn('motivo: "Con\\nsalto', contenido)


if __name__ == "__main__":
    unittest.main()
