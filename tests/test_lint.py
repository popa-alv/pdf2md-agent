# -*- coding: utf-8 -*-
"""Pruebas unitarias para el lint determinista de Markdown, Mermaid y tablas."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import sincronizar as sc  # noqa: E402


class TestLintMermaid(unittest.TestCase):
    def test_mermaid_valido(self) -> None:
        md = """# Diagrama
```mermaid
flowchart TD
    A["Inicio (inicio)"] --> B["Fin [1]"]
```
"""
        res = sc.lint_markdown(md)
        self.assertTrue(res.es_valido)
        self.assertEqual(res.errores, [])

    def test_mermaid_tipo_invalido(self) -> None:
        md = """# Diagrama
```mermaid
    A --> B
```
"""
        res = sc.lint_markdown(md)
        self.assertFalse(res.es_valido)
        self.assertTrue(any("tipo de diagrama" in e for e in res.errores))

    def test_mermaid_comillas_desparejadas(self) -> None:
        md = """# Diagrama
```mermaid
flowchart TD
    A["Inicio --> B
```
"""
        res = sc.lint_markdown(md)
        self.assertFalse(res.es_valido)
        self.assertTrue(any("comillas dobles desparejadas" in e for e in res.errores))

    def test_mermaid_etiquetas_sin_comillas_corchetes(self) -> None:
        md = """# Diagrama
```mermaid
flowchart TD
    A[Inicio (nota adicional)] --> B
```
"""
        res = sc.lint_markdown(md)
        self.assertFalse(res.es_valido)
        self.assertTrue(any("etiqueta con ()/{}" in e for e in res.errores))

    def test_mermaid_etiquetas_sin_comillas_parentesis(self) -> None:
        md = """# Diagrama
```mermaid
graph LR
    A(Nodo con [corchete]) --> B
```
"""
        res = sc.lint_markdown(md)
        self.assertFalse(res.es_valido)
        self.assertTrue(any("etiqueta con []/{}" in e for e in res.errores))

    def test_mermaid_etiquetas_sin_comillas_llaves(self) -> None:
        md = """# Diagrama
```mermaid
flowchart TD
    A{Condicion (opcional)?} -->|Si| B
```
"""
        res = sc.lint_markdown(md)
        self.assertFalse(res.es_valido)
        self.assertTrue(any("etiqueta con ()/[]" in e for e in res.errores))


class TestLintTablas(unittest.TestCase):
    def test_tabla_valida(self) -> None:
        md = """# Datos
| Col 1 | Col 2 | Col 3 |
| :--- | :---: | ---: |
| A | B | C |
| D | E | F |
"""
        res = sc.lint_markdown(md)
        self.assertTrue(res.es_valido)

    def test_tabla_fila_con_menos_columnas(self) -> None:
        md = """# Datos
| Col 1 | Col 2 | Col 3 |
| --- | --- | --- |
| A | B |
"""
        res = sc.lint_markdown(md)
        self.assertFalse(res.es_valido)
        self.assertTrue(any("Tabla: fila con 2 columnas" in e for e in res.errores))

    def test_tabla_separador_inconsistente(self) -> None:
        md = """# Datos
| Col 1 | Col 2 |
| --- | --- | --- |
| A | B |
"""
        res = sc.lint_markdown(md)
        self.assertFalse(res.es_valido)
        self.assertTrue(any("Tabla: separador con 3 columnas" in e for e in res.errores))


class TestLintTextoYPaginas(unittest.TestCase):
    def test_marcador_texto_literal_falla(self) -> None:
        md = "# Apuntes\nContenido normal.\n\n@texto\n"
        res = sc.lint_markdown(md)
        self.assertFalse(res.es_valido)
        self.assertTrue(any("@texto" in e for e in res.errores))

    def test_paginas_visuales_faltantes(self) -> None:
        md = "# Documento final\n<!-- pág. 3 -->\nTexto de pág 3\n"
        vis = "<!-- pág. 3 -->\nTexto de pág 3\n"
        res = sc.lint_markdown(md, revisar_paginas=[3, 7], visuales_texto=vis)
        self.assertFalse(res.es_valido)
        self.assertTrue(any("Página 7" in e for e in res.errores))

    def test_avisos_ilegible_y_resumen(self) -> None:
        md = "# Doc\n<!-- pág. 4 -->\nTexto con [ilegible] en la formula."
        vis = "<!-- pág. 4 -->\nTexto con [ilegible] en la formula."
        extraido = {4: " ".join(["palabra"] * 50)}  # 50 palabras extraidas frente a ~6 en vis
        res = sc.lint_markdown(
            md,
            revisar_paginas=[4],
            visuales_texto=vis,
            texto_extraido_por_pagina=extraido,
        )
        self.assertTrue(res.es_valido)  # Los avisos no invalidan
        self.assertTrue(any("[ilegible]" in a for a in res.avisos))
        self.assertTrue(any("posible resumen" in a for a in res.avisos))

    def test_aviso_resumen_ignorado_en_arrobatexto(self) -> None:
        md = "# Doc\n<!-- pág. 4 -->\nTexto largo conservado..."
        vis = "<!-- pág. 4 -->\n@texto\n"
        extraido = {4: " ".join(["palabra"] * 50)}
        res = sc.lint_markdown(
            md,
            revisar_paginas=[4],
            visuales_texto=vis,
            texto_extraido_por_pagina=extraido,
        )
        self.assertTrue(res.es_valido)
        self.assertEqual(res.avisos, [])

    def test_mermaid_formas_estandar_y_corchetes_entrecomillados(self) -> None:
        md = """# Diagrama con formas validas
```mermaid
flowchart TD
    A([Inicio ovalado]) --> B[(Base de Datos)]
    B --> C((Fin circular))
    C --> D[[Subrutina]]
    D --> E{{Hexagono}}
    E --> F["Etiqueta con [corchetes] y (parentesis) segura"]
```
"""
        res = sc.lint_markdown(md)
        self.assertTrue(res.es_valido, f"Errores inesperados: {res.errores}")

    def test_tabla_con_pipes_escapados_y_en_codigo(self) -> None:
        md = """# Tablas
| Expresión | Significado |
| :--- | :--- |
| $P(A \\| B)$ | Probabilidad condicionada |
| a \\|\\| b | Operador OR |

```markdown
| Tabla falsa | En codigo |
| --- |
| 1 |
```
"""
        res = sc.lint_markdown(md)
        self.assertTrue(res.es_valido, f"Errores inesperados: {res.errores}")

    def test_mermaid_xychart_beta_valido(self) -> None:
        md = """# Gráfico
```mermaid
xychart-beta
    title "Ventas"
    x-axis [ene, feb]
    bar [10, 20]
```
"""
        res = sc.lint_markdown(md)
        self.assertTrue(res.es_valido, f"Errores inesperados: {res.errores}")

    def test_mermaid_sin_cerrar_falla(self) -> None:
        md = "# Diagrama\n```mermaid\nflowchart TD\n    A --> B\n"
        res = sc.lint_markdown(md)
        self.assertFalse(res.es_valido)
        self.assertTrue(any("sin cerrar" in e for e in res.errores))

    def test_bloque_revisar_residual_falla(self) -> None:
        md = "# Doc\n<!-- REVISAR pág. 1 | motivos=grafico -->\ntexto\n<!-- /REVISAR -->\n"
        res = sc.lint_markdown(md)
        self.assertFalse(res.es_valido)
        self.assertTrue(any("REVISAR" in e for e in res.errores))

    def test_arrobatexto_en_codigo_no_falla(self) -> None:
        md = "# Doc\n```text\n@texto\n```\n"
        res = sc.lint_markdown(md)
        self.assertTrue(res.es_valido, f"Errores inesperados: {res.errores}")

    def test_tabla_con_codigo_inline_y_doble_backslash_pipe(self) -> None:
        md = """# Tablas
| Código | Nota |
| :--- | :--- |
| `a | b` | valor |
| fin \\\\| | otro |
"""
        res = sc.lint_markdown(md)
        self.assertFalse(res.es_valido)  # la segunda fila tiene 3 columnas reales por \\|

        md_ok = """# Tablas
| Código | Nota |
| :--- | :--- |
| `a | b` | valor |
| `$|x|$` | valor absoluto |
"""
        res_ok = sc.lint_markdown(md_ok)
        self.assertTrue(res_ok.es_valido, f"Errores inesperados: {res_ok.errores}")


if __name__ == "__main__":
    unittest.main()
