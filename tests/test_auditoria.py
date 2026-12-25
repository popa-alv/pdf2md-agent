# -*- coding: utf-8 -*-
"""Pruebas de la Fase 0 (auditoria). Solo stdlib: no abren PDFs reales."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import sincronizar as sc  # noqa: E402


def config_prueba() -> dict:
    return sc.leer_config(Path("no-existe.json"))


def tocar(ruta: Path, contenido: str = "") -> Path:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_text(contenido, encoding="utf-8")
    return ruta


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.raiz = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def auditar(self, **kwargs):
        return sc.auditar(self.raiz, config_prueba(), con_paginas=False, **kwargs)


class TestDescubrimiento(Base):
    def test_solo_carpetas_con_markdown(self) -> None:
        tocar(self.raiz / "A" / "uno.pdf")
        tocar(self.raiz / "A" / "dos.pdf")
        tocar(self.raiz / "A" / "Markdown AI" / "uno.md", "# uno")
        tocar(self.raiz / "B" / "tres.pdf")
        tocar(self.raiz / "A" / "Sub" / "cuatro.pdf")
        tocar(self.raiz / "A" / "Sub" / "Markdown IA" / "cuatro.md", "# cuatro")

        resultado = self.auditar()

        self.assertEqual(len(resultado.carpetas), 2)
        self.assertEqual(resultado.sin_activar, 1)  # B
        nombres = sorted(c.padre.name for c in resultado.carpetas)
        self.assertEqual(nombres, ["A", "Sub"])

    def test_grafias_ai_e_ia(self) -> None:
        tocar(self.raiz / "X" / "a.pdf")
        tocar(self.raiz / "X" / "Markdown IA" / "a.md", "# a")
        resultado = self.auditar()
        self.assertEqual(resultado.carpetas[0].grafia, "Markdown IA")

    def test_no_entra_dentro_de_la_carpeta_markdown(self) -> None:
        tocar(self.raiz / "X" / "a.pdf")
        tocar(self.raiz / "X" / "Markdown AI" / "a.md", "# a")
        tocar(self.raiz / "X" / "Markdown AI" / "otra" / "b.pdf")
        resultado = self.auditar()
        self.assertEqual(len(resultado.carpetas), 1)
        self.assertEqual(len(resultado.carpetas[0].pdfs), 1)


class TestReconciliacion(Base):
    def test_falta_y_huerfano(self) -> None:
        tocar(self.raiz / "A" / "uno.pdf")
        tocar(self.raiz / "A" / "dos.pdf")
        tocar(self.raiz / "A" / "Markdown AI" / "uno.md", "# uno")
        tocar(self.raiz / "A" / "Markdown AI" / "suelto.md", "# suelto")

        carpeta = self.auditar().carpetas[0]

        self.assertEqual({p.nombre: p.estado for p in carpeta.pdfs}, {"uno.pdf": "OK", "dos.pdf": "FALTA"})
        self.assertEqual([h.name for h in carpeta.huerfanos], ["suelto.md"])

    def test_marcador_revisar(self) -> None:
        tocar(self.raiz / "A" / "uno.pdf")
        tocar(self.raiz / "A" / "Markdown AI" / "uno.md",
              "# uno\n\n<!-- REVISAR pág. 3 | motivos=grafico | render/pagina-003.png -->\n")
        self.assertEqual(self.auditar().carpetas[0].pdfs[0].estado, "REVISAR")

    def test_pdf_mas_nuevo_no_cambia_el_estado(self) -> None:
        pdf = tocar(self.raiz / "A" / "uno.pdf")
        md = tocar(self.raiz / "A" / "Markdown AI" / "uno.md", "# uno")
        os.utime(md, (1_600_000_000, 1_600_000_000))
        os.utime(pdf, (1_600_001_000, 1_600_001_000))  # +1000 s

        # El PDF pudo generarse desde el .md: no se reconvierte ni se marca pendiente.
        self.assertEqual(self.auditar().carpetas[0].pdfs[0].estado, "OK")

    def test_md_vacio_cuenta_como_falta(self) -> None:
        tocar(self.raiz / "A" / "uno.pdf")
        tocar(self.raiz / "A" / "Markdown AI" / "uno.md", "")
        self.assertEqual(self.auditar().carpetas[0].pdfs[0].estado, "FALTA")

    def test_acentos_y_mayusculas(self) -> None:
        tocar(self.raiz / "A" / "Canción.PDF")
        tocar(self.raiz / "A" / "Markdown AI" / "canción.md", "# cancion")
        carpeta = self.auditar().carpetas[0]
        self.assertEqual(carpeta.pdfs[0].estado, "OK")
        self.assertEqual(carpeta.huerfanos, [])


class TestPresentacion(Base):
    def test_tabla_y_json(self) -> None:
        tocar(self.raiz / "A" / "uno.pdf")
        tocar(self.raiz / "A" / "Markdown AI" / "uno.md", "# uno")
        resultado = self.auditar()

        self.assertIn("TOTAL (1 carpetas)", sc.tabla(resultado))
        datos = sc.resumen_json(resultado)
        self.assertEqual(datos["totales"]["pdfs"], 1)
        self.assertEqual(datos["totales"]["faltan"], 0)


class TestConversion(Base):
    def test_nombre_trabajo_unico_por_padre(self) -> None:
        uno = self.raiz / "A" / "Tarea 0.pdf"
        dos = self.raiz / "B" / "Tarea 0.pdf"
        tocar(uno)
        tocar(dos)
        self.assertNotEqual(sc.nombre_trabajo(uno), sc.nombre_trabajo(dos))
        self.assertEqual(sc.nombre_trabajo(uno), sc.nombre_trabajo(self.raiz / "A" / "Tarea 0.pdf"))

    def test_nombre_trabajo_sin_caracteres_invalidos(self) -> None:
        pdf = self.raiz / "A" / 'T1: "intro" / repaso?.pdf'
        self.assertNotRegex(sc.nombre_trabajo(pdf), r'[<>:"/\\|?*]')

    def test_paginas_revisar(self) -> None:
        borrador = tocar(
            self.raiz / "borrador.md",
            "# x\n<!-- REVISAR pág. 3 | motivos=grafico -->\n"
            "<!-- REVISAR pág. 12 | motivos=imagen -->\n<!-- REVISAR pág. 3 | motivos=tabla -->\n",
        )
        self.assertEqual(sc.paginas_revisar(borrador), [3, 12])

    def test_sin_acentos(self) -> None:
        self.assertEqual(sc.sin_acentos("Exámenes/Teoría"), "Examenes/Teoria")


if __name__ == "__main__":
    unittest.main()
