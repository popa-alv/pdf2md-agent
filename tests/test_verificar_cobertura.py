# -*- coding: utf-8 -*-
"""Pruebas unitarias para verificar_cobertura.py."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = RAIZ / "skills" / "pdf-a-markdown" / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import verificar_cobertura as vc  # noqa: E402


class TestVerificarCobertura(unittest.TestCase):
    def test_nfkc_ligaduras_y_decimal_latex(self) -> None:
        self.assertEqual(vc.tokens("e\ufb01caz"), ["eficaz"])
        self.assertIn("0,5", vc.tokens("valor $0{,}5$ exacto"))

    def test_limpiar_markdown_quita_comentarios_y_urls(self) -> None:
        limpio = vc.limpiar_markdown("<!-- pág. 99 -->\n[link](https://example.com/123)\nTexto")
        self.assertNotIn("99", limpio)
        self.assertNotIn("123", limpio)
        self.assertIn("Texto", limpio)

    def test_cli_json_detecta_cifra_oculta_por_comentario(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            trabajo = Path(tmp)
            pdf = trabajo / "falso.pdf"
            pdf.write_bytes(b"%PDF-1.4\n")
            (trabajo / "texto_completo.txt").write_text("Balance total 99 euros", encoding="utf-8")
            md = trabajo / "salida.md"
            md.write_text("<!-- pág. 99 -->\nBalance total euros\n", encoding="utf-8")

            res = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "verificar_cobertura.py"), str(pdf), str(md), "--trabajo", str(trabajo), "--json"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
            )
            self.assertEqual(res.returncode, 1)
            datos = json.loads(res.stdout)
            self.assertEqual(datos["estado"], "problemas")
            self.assertIn("99", datos["numeros_ausentes"])


if __name__ == "__main__":
    unittest.main()
