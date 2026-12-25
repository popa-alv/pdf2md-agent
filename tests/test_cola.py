# -*- coding: utf-8 -*-
"""Pruebas de --nuevos y de la cola explicita (--pendientes).

Solo stdlib: no abren PDFs ni lanzan la skill de conversion.
"""
from __future__ import annotations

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
        self.config = config_prueba()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def auditar(self, **kwargs):
        return sc.auditar(self.raiz, self.config, con_paginas=False, **kwargs)


class TestNuevos(Base):
    def test_por_defecto_sigue_ignorando_carpetas_sin_markdown(self) -> None:
        tocar(self.raiz / "B" / "tres.pdf")
        resultado = self.auditar()
        self.assertEqual(resultado.carpetas, [])
        self.assertEqual(resultado.sin_activar, 1)

    def test_incluir_sin_carpeta_lista_el_pdf(self) -> None:
        tocar(self.raiz / "B" / "tres.pdf")
        resultado = self.auditar(incluir_sin_carpeta=True)

        self.assertEqual(len(resultado.carpetas), 1)
        carpeta = resultado.carpetas[0]
        self.assertTrue(carpeta.nueva)
        self.assertEqual(carpeta.grafia, "Markdown AI")
        self.assertEqual(carpeta.markdown, self.raiz / "B" / "Markdown AI")
        self.assertEqual([p.estado for p in carpeta.pdfs], ["SIN_CARPETA"])
        self.assertEqual(resultado.sin_activar, 0)

    def test_incluir_sin_carpeta_no_mezcla_las_que_ya_tienen(self) -> None:
        tocar(self.raiz / "A" / "uno.pdf")
        tocar(self.raiz / "A" / "Markdown AI" / "uno.md", "# uno")
        tocar(self.raiz / "B" / "dos.pdf")

        resultado = self.auditar(incluir_sin_carpeta=True)

        self.assertEqual([c.padre.name for c in resultado.carpetas], ["A", "B"])
        self.assertEqual(resultado.total("OK"), 1)
        self.assertEqual(resultado.total("SIN_CARPETA"), 1)
        self.assertEqual(sc.pendientes_de(resultado)[0][1].ruta.name, "dos.pdf")

    def test_pendientes_excluye_los_ok(self) -> None:
        tocar(self.raiz / "A" / "uno.pdf")
        tocar(self.raiz / "A" / "Markdown AI" / "uno.md", "# uno")
        self.assertEqual(sc.pendientes_de(self.auditar()), [])

    def test_raices_por_defecto_quita_las_anidadas(self) -> None:
        config = dict(self.config, raices={"UNI": str(self.raiz), "UNI-4-1": str(self.raiz / "Sub")})
        self.assertEqual(sc.raices_por_defecto(config), [self.raiz])


class TestCola(Base):
    def test_leer_cola_ignora_comentarios_y_vacias(self) -> None:
        fichero = tocar(
            self.raiz / "pendientes.txt",
            "# cola\n\nC:\\uno.pdf\n  # otra nota\nC:\\dos.pdf\n\n",
        )
        self.assertEqual(sc.leer_cola(fichero), ["C:\\uno.pdf", "C:\\dos.pdf"])

    def test_escribir_y_leer_ida_y_vuelta(self) -> None:
        rutas = [self.raiz / "A" / "uno.pdf", self.raiz / "B" / "dos.pdf"]
        fichero = sc.escribir_cola(rutas, self.raiz / "pendientes.txt")

        self.assertTrue(fichero.is_file())
        self.assertEqual(sc.leer_cola(fichero), [str(r) for r in rutas])
        self.assertTrue(fichero.read_text(encoding="utf-8").startswith("#"))

    def test_resolver_carpeta_no_entra_en_subcarpetas(self) -> None:
        tocar(self.raiz / "Ej" / "uno.pdf")
        tocar(self.raiz / "Ej" / "dos.pdf")
        tocar(self.raiz / "Ej" / "Sub" / "tres.pdf")

        rutas, faltan = sc.resolver_rutas([str(self.raiz / "Ej")], self.config)

        self.assertEqual(faltan, [])
        self.assertEqual([p.name for p in rutas], ["dos.pdf", "uno.pdf"])

    def test_resolver_ignora_temporales_y_duplicados(self) -> None:
        uno = tocar(self.raiz / "Ej" / "uno.pdf")
        tocar(self.raiz / "Ej" / "~$uno.pdf")

        rutas, _ = sc.resolver_rutas([str(self.raiz / "Ej"), str(uno), str(uno)], self.config)

        self.assertEqual(rutas, [uno])

    def test_resolver_ruta_inexistente(self) -> None:
        rutas, faltan = sc.resolver_rutas([str(self.raiz / "no-existe")], self.config)
        self.assertEqual(rutas, [])
        self.assertEqual(len(faltan), 1)

    def test_resolver_acepta_un_pdf_suelto(self) -> None:
        pdf = tocar(self.raiz / "suelto.pdf")
        rutas, faltan = sc.resolver_rutas([str(pdf)], self.config)
        self.assertEqual((rutas, faltan), ([pdf], []))


class TestSincronizarRutas(Base):
    def test_sin_carpeta_planifica_crearla(self) -> None:
        pdf = tocar(self.raiz / "Ej" / "uno.pdf")

        resultados, omitidos = sc.sincronizar_rutas([pdf], self.config, seco=True)

        self.assertEqual(omitidos, 0)
        self.assertEqual(len(resultados), 1)
        self.assertEqual(resultados[0].estado, "PENDIENTE")
        self.assertEqual(resultados[0].destino, self.raiz / "Ej" / "Markdown AI" / "uno.md")
        self.assertIn("Markdown AI", resultados[0].nota)
        self.assertFalse((self.raiz / "Ej" / "Markdown AI").exists())

    def test_salta_lo_ya_convertido(self) -> None:
        pdf = tocar(self.raiz / "A" / "uno.pdf")
        tocar(self.raiz / "A" / "Markdown AI" / "uno.md", "# uno")

        resultados, _ = sc.sincronizar_rutas([pdf], self.config, seco=True)

        self.assertEqual(resultados[0].estado, "SALTADO")
        self.assertEqual(resultados[0].destino, self.raiz / "A" / "Markdown AI" / "uno.md")

    def test_bloquea_los_que_conservan_revisar(self) -> None:
        pdf = tocar(self.raiz / "A" / "uno.pdf")
        tocar(self.raiz / "A" / "Markdown AI" / "uno.md", "<!-- REVISAR pág. 2 | motivos=grafico -->\n")

        resultados, _ = sc.sincronizar_rutas([pdf], self.config, seco=True)

        self.assertEqual(resultados[0].estado, "BLOQUEADO")

    def test_respeta_el_limite(self) -> None:
        pdfs = [tocar(self.raiz / "A" / f"{n}.pdf") for n in ("uno", "dos", "tres")]

        resultados, omitidos = sc.sincronizar_rutas(pdfs, self.config, seco=True, limite=1)

        self.assertEqual(omitidos, 2)
        self.assertEqual([r.estado for r in resultados], ["PENDIENTE"])

    def test_el_barrido_completo_no_crea_carpetas(self) -> None:
        pdf = tocar(self.raiz / "A" / "uno.pdf")

        resultados, _carpetas, _omitidos = sc.sincronizar(self.raiz, self.config)

        self.assertEqual(resultados, [])
        self.assertFalse((self.raiz / "A" / "Markdown AI").exists())
        self.assertTrue(pdf.is_file())


if __name__ == "__main__":
    unittest.main()
