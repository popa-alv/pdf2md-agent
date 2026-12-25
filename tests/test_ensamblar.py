import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = RAIZ / "skills" / "pdf-a-markdown" / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import ensamblar_md  # noqa: E402


class TestEnsamblarVisuales(unittest.TestCase):
    def test_leer_visuales_bloques_orden_natural_sin_visuales_md(self):
        with tempfile.TemporaryDirectory() as tmp:
            carpeta = Path(tmp)
            (carpeta / "borrador.md").write_text(
                (
                    "<!-- REVISAR pág. 1 -->\n"
                    "````text\n"
                    "bruto 1\n"
                    "````\n"
                    "<!-- /REVISAR -->\n\n"
                    "<!-- REVISAR pág. 2 -->\n"
                    "````text\n"
                    "bruto 2\n"
                    "````\n"
                    "<!-- /REVISAR -->\n\n"
                    "<!-- REVISAR pág. 10 -->\n"
                    "````text\n"
                    "bruto 10\n"
                    "````\n"
                    "<!-- /REVISAR -->\n"
                ),
                encoding="utf-8",
            )
            (carpeta / "visuales-10.md").write_text(
                "<!-- pág. 10 -->\nBloque 10\n\n<!-- pág. 2 -->\nSobrescrito por 10\n",
                encoding="utf-8",
            )
            (carpeta / "visuales-2.md").write_text(
                "<!-- pág. 2 -->\nBloque 2\n",
                encoding="utf-8",
            )
            (carpeta / "visuales-1.md").write_text(
                "\ufeff<!-- pág. 1 -->\nBloque 1\n",
                encoding="utf-8",
            )

            orden = [
                f.name
                for f in sorted(
                    [p for p in carpeta.iterdir() if ensamblar_md._es_archivo_visual(p)],
                    key=ensamblar_md._clave_natural,
                )
            ]
            self.assertEqual(orden, ["visuales-1.md", "visuales-2.md", "visuales-10.md"])

            visuales = ensamblar_md.leer_visuales(carpeta)
            self.assertEqual(visuales[1], "Bloque 1")
            self.assertEqual(visuales[2], "Sobrescrito por 10")
            self.assertEqual(visuales[10], "Bloque 10")

            salida = carpeta / "final.md"
            res = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "ensamblar_md.py"), str(carpeta), str(salida)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res.returncode, 0, msg=res.stdout + res.stderr)
            contenido = salida.read_text(encoding="utf-8")
            self.assertIn("<!-- pág. 1 -->\nBloque 1", contenido)
            self.assertIn("<!-- pág. 2 -->\nSobrescrito por 10", contenido)
            self.assertIn("<!-- pág. 10 -->\nBloque 10", contenido)
            self.assertNotIn("<!-- REVISAR", contenido)

    def test_visuales_md_prevalece_e_ignora_bak(self):
        with tempfile.TemporaryDirectory() as tmp:
            carpeta = Path(tmp)
            (carpeta / "visuales-01.md").write_text(
                "<!-- pág. 1 -->\nDesde bloque 01\n\n<!-- pág. 2 -->\nSolo bloque 01\n",
                encoding="utf-8",
            )
            (carpeta / "visuales-01.bak.md").write_text(
                "<!-- pág. 1 -->\nDesde backup\n\n<!-- pág. 3 -->\nSolo backup\n",
                encoding="utf-8",
            )
            (carpeta / "visuales.md").write_text(
                "<!-- pág. 1 -->\nDesde visuales principal\n",
                encoding="utf-8",
            )

            self.assertFalse(ensamblar_md._es_archivo_visual(carpeta / "visuales-01.bak.md"))
            self.assertTrue(ensamblar_md._es_archivo_visual(carpeta / "visuales-01.md"))
            self.assertTrue(ensamblar_md._es_archivo_visual(carpeta / "visuales.md"))

            visuales = ensamblar_md.leer_visuales(carpeta)
            self.assertEqual(visuales[1], "Desde visuales principal")
            self.assertEqual(visuales[2], "Solo bloque 01")
            self.assertNotIn(3, visuales)

    def test_ignora_visuales_old_y_respeta_fences(self):
        with tempfile.TemporaryDirectory() as tmp:
            carpeta = Path(tmp)
            (carpeta / "visuales-old.md").write_text("<!-- pág. 1 -->\nVIEJO\n", encoding="utf-8")
            (carpeta / "visuales.md").write_text(
                "\ufeff<!-- pág. 1 -->\n```markdown\n<!-- pág. 2 -->\n```\nFin p1\n",
                encoding="utf-8",
            )
            self.assertFalse(ensamblar_md._es_archivo_visual(carpeta / "visuales-old.md"))
            visuales = ensamblar_md.leer_visuales(carpeta)
            self.assertIn(1, visuales)
            self.assertNotIn(2, visuales)
            self.assertIn("Fin p1", visuales[1])


if __name__ == "__main__":
    unittest.main()
