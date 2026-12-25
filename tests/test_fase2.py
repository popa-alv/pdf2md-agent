# -*- coding: utf-8 -*-
"""Pruebas unitarias para las mejoras de Bloque A y Bloque B (Fase 2 determinista).

Solo stdlib: no abre PDFs reales ni requiere herramientas externas.
Usa una skill simulada en directorio temporal via PDF2MD_SKILL.
"""
from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import sincronizar as sc  # noqa: E402


def crear_skill_simulada(raiz_skill: Path) -> Path:
    """Crea los scripts minimos de la skill para probar el flujo sin herramientas externas."""
    scripts = raiz_skill / "scripts"
    scripts.mkdir(parents=True, exist_ok=True)

    # preparar_pdf.py: crea borrador.md y resumen.json con firma
    preparar_py = scripts / "preparar_pdf.py"
    preparar_py.write_text("""# -*- coding: utf-8 -*-
import sys, json
from pathlib import Path

pdf = Path(sys.argv[1])
trabajo = Path(sys.argv[2])
trabajo.mkdir(parents=True, exist_ok=True)

# Escribir borrador.md segun nombre o contenido
borrador = trabajo / "borrador.md"
if "visual" in pdf.name.lower():
    borrador.write_text(
        "# Titulo Tema\\n"
        "<!-- REVISAR pág. 2 | motivos=grafico -->\\n````text\\nTexto p2\\n````\\n<!-- /REVISAR -->\\n"
        "<!-- REVISAR pág. 5 | motivos=tabla -->\\n````text\\nTexto p5\\n````\\n<!-- /REVISAR -->\\n",
        encoding="utf-8"
    )
    paginas_rev = [2, 5]
else:
    borrador.write_text("# Titulo Tema\\nContenido de solo texto sin marcas.\\n", encoding="utf-8")
    paginas_rev = []

st = pdf.stat()
resumen = trabajo / "resumen.json"
resumen.write_text(
    json.dumps({
        "paginas": 5 if paginas_rev else 1,
        "capa_de_texto": True,
        "paginas_a_revisar_visualmente": paginas_rev,
        "paginas_tabla": [],
        "firma": {"tam": st.st_size, "mtime": int(st.st_mtime)},
    }, indent=2),
    encoding="utf-8"
)
""", encoding="utf-8")

    # ensamblar_md.py: sustituye bloques REVISAR con visuales*.md en orden natural
    ensamblar_py = scripts / "ensamblar_md.py"
    ensamblar_py.write_text("""# -*- coding: utf-8 -*-
import re, sys
from pathlib import Path

trabajo = Path(sys.argv[1])
final = Path(sys.argv[2])

borrador = trabajo / "borrador.md"
texto = borrador.read_text(encoding="utf-8") if borrador.is_file() else "# final"

def clave_nat(nombre):
    return [(0, int(p)) if p.isdigit() else (1, p) for p in re.split(r"(\\d+)", nombre.casefold()) if p]

bloques = []
principal = None
for p in trabajo.iterdir():
    if not p.is_file():
        continue
    low = p.name.casefold()
    if not re.fullmatch(r"visuales(?:-\\d+)?\\.md", low):
        continue
    if low == "visuales.md":
        principal = p
    else:
        bloques.append(p)
bloques.sort(key=lambda p: clave_nat(p.name))
if principal is not None:
    bloques.append(principal)

ENTRADA = re.compile(r"^<!--\\s*p[áa]g\\.\\s*(\\d+)\\s*-->[ \\t]*$", re.M | re.I)
por_pag = {}
for vis in bloques:
    partes = ENTRADA.split(vis.read_text(encoding="utf-8-sig"))
    for i in range(1, len(partes) - 1, 2):
        por_pag[int(partes[i])] = partes[i + 1].strip()

BLOQUE = re.compile(r"<!-- REVISAR pág\\. (\\d+)[^\\n]*?-->\\n(.*?)\\n<!-- /REVISAR -->", re.S)
def sustituir(m):
    p = int(m.group(1))
    if p in por_pag:
        return f"<!-- pág. {p} -->\\n{por_pag[p]}"
    return m.group(0)

texto = BLOQUE.sub(sustituir, texto)
final.write_text(texto, encoding="utf-8")
""", encoding="utf-8")

    # verificar_cobertura.py: sale con 0 y porcentaje
    verificar_py = scripts / "verificar_cobertura.py"
    verificar_py.write_text("""# -*- coding: utf-8 -*-
import sys
final = sys.argv[2]
if "error_cobertura" in final.lower():
    print("cobertura insuficiente: 40.0 %")
    sys.exit(1)
print("cobertura: 99.6 % (palabras coincidentes)")
sys.exit(0)
""", encoding="utf-8")

    return raiz_skill


def tocar(ruta: Path, contenido: str = "") -> Path:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_text(contenido, encoding="utf-8")
    return ruta


class TestBloqueA(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.config = sc.leer_config(Path("no-existe.json"))
        self.config["trabajo"] = str(self.tmp / "trabajo")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_a1_recorrer_ignora_patrones_configurados(self) -> None:
        patron = sc.compilar_patron(self.config["carpeta_markdown"])
        tocar(self.tmp / "A" / "ignorado.custom.pdf")
        tocar(self.tmp / "A" / "valido.pdf")

        # Sin ignorar especifico: encuentra los dos
        _, _, _, pdfs1 = next(sc.recorrer(self.tmp / "A", patron, 1))
        self.assertEqual(len(pdfs1), 2)

        # Con patron custom en config
        ignorar = ["*.custom.pdf"]
        _, _, _, pdfs2 = next(sc.recorrer(self.tmp / "A", patron, 1, ignorar=ignorar))
        self.assertEqual([p.name for p in pdfs2], ["valido.pdf"])

    def test_a2_archivar_si_cambio_firma(self) -> None:
        pdf = tocar(self.tmp / "Doc.pdf", "contenido 1")
        trabajo = self.tmp / "trabajo" / "Doc-1234"
        trabajo.mkdir(parents=True)

        # 1. Sin resumen.json -> no archiva nada
        self.assertIsNone(sc.archivar_si_cambio(pdf, trabajo))

        # 2. Con resumen.json coincidente -> no archiva nada
        st = pdf.stat()
        resumen = trabajo / "resumen.json"
        resumen.write_text(json.dumps({"firma": {"tam": st.st_size, "mtime": int(st.st_mtime)}}), encoding="utf-8")
        vis = tocar(trabajo / "visuales.md", "<!-- pág. 1 -->\ntexto")
        self.assertIsNone(sc.archivar_si_cambio(pdf, trabajo))
        self.assertTrue(vis.is_file())

        # 3. PDF modificado (tamano diferente) -> archiva visuales*.md y encabezados.txt
        pdf.write_text("contenido 2 mas largo", encoding="utf-8")
        enc = tocar(trabajo / "encabezados.txt", "Tema 1")
        destino = sc.archivar_si_cambio(pdf, trabajo)

        self.assertIsNotNone(destino)
        self.assertTrue(destino.is_dir())
        self.assertFalse(vis.exists())
        self.assertFalse(enc.exists())
        self.assertTrue((destino / "visuales.md").is_file())
        self.assertTrue((destino / "encabezados.txt").is_file())

    def test_a4_ruta_trabajo_base(self) -> None:
        cfg = {"trabajo": str(self.tmp / "mi_trabajo")}
        self.assertEqual(sc.ruta_trabajo_base(cfg), self.tmp / "mi_trabajo")

    def test_a6_resolver_skill_dinamico(self) -> None:
        skill_dir = self.tmp / "mi_skill"
        with mock.patch.dict(os.environ, {"PDF2MD_SKILL": str(skill_dir)}):
            self.assertEqual(sc.resolver_skill(), skill_dir)


class TestBloqueBFase2(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.skill_dir = crear_skill_simulada(self.tmp / "skill")
        self._env_patch = mock.patch.dict(os.environ, {"PDF2MD_SKILL": str(self.skill_dir)})
        self._env_patch.start()
        self.addCleanup(self._env_patch.stop)

        self.config = sc.leer_config(Path("no-existe.json"))
        self.config["trabajo"] = str(self.tmp / "trabajo")
        self.config["raices"] = {"TEST": str(self.tmp / "apuntes")}
        self.config["conversion"]["sobrescribir_con_bak"] = True

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_b3_generar_revisar_md_solo_bloques_y_troceado(self) -> None:
        trabajo = self.tmp / "trabajo_test"
        trabajo.mkdir(parents=True)
        borrador = """# 1. Introducción
<!-- pág. 1 -->
Texto normal de p1.

## 2. Sección Principal
<!-- REVISAR pág. 2 | motivos=grafico -->
Texto borrador de p2.

### 2.1 Subtema
<!-- REVISAR pág. 3 | motivos=tabla -->
Texto borrador de p3.
"""
        # Con max_bloque grande: genera un solo revisar.md
        rutas = sc.generar_revisar_md(trabajo, borrador, [2, 3], max_bloque=40)
        self.assertEqual(len(rutas), 1)
        self.assertEqual(rutas[0].name, "revisar.md")
        contenido = rutas[0].read_text(encoding="utf-8")
        self.assertIn("## Página 2", contenido)
        self.assertIn("## 2. Sección Principal", contenido)
        self.assertIn("## Página 3", contenido)
        self.assertIn("### 2.1 Subtema", contenido)
        # No incluye el texto de la pagina 1 (ahorro de tokens)
        self.assertNotIn("Texto normal de p1", contenido)

        # Troceado con max_bloque = 1: genera revisar.md (indice) + revisar-01.md + revisar-02.md
        rutas_troceadas = sc.generar_revisar_md(trabajo, borrador, [2, 3], max_bloque=1)
        self.assertEqual(len(rutas_troceadas), 3)
        nombres = [r.name for r in rutas_troceadas]
        self.assertIn("revisar.md", nombres)
        self.assertIn("revisar-01.md", nombres)
        self.assertIn("revisar-02.md", nombres)

    def test_b2_preparar_sin_paginas_visuales_publica_directo(self) -> None:
        pdf = tocar(self.tmp / "apuntes" / "Tema_Texto.pdf", "pdf sin imagenes")
        res = sc.preparar_uno(pdf, self.config)
        self.assertEqual(res["estado"], "publicado")
        self.assertEqual(res["estrategia"], "directo")
        self.assertTrue((self.tmp / "apuntes" / "Markdown AI" / "Tema_Texto.md").is_file())

    def test_b2_preparar_con_paginas_visuales_genera_revisar(self) -> None:
        pdf = tocar(self.tmp / "apuntes" / "Tema_Visual.pdf", "pdf con visuales")
        res = sc.preparar_uno(pdf, self.config)
        self.assertEqual(res["estado"], "preparado")
        self.assertEqual(res["estrategia"], "subagente")
        self.assertEqual(res["paginas_visuales"], [2, 5])
        trabajo = Path(res["trabajo"])
        self.assertTrue((trabajo / "revisar.md").is_file())

    def test_b4_publicar_uno_exito_con_bak(self) -> None:
        pdf = tocar(self.tmp / "apuntes" / "Tema_Visual.pdf", "pdf")
        # 1. Preparar
        sc.preparar_uno(pdf, self.config)
        trabajo = sc.ruta_trabajo_base(self.config) / sc.nombre_trabajo(pdf)

        # 2. Simular transcripcion del subagente visual en visuales.md
        tocar(
            trabajo / "visuales.md",
            "<!-- pág. 2 -->\n```mermaid\nflowchart TD\n  A[\"Inicio\"] --> B[\"Fin\"]\n```\n\n"
            "<!-- pág. 5 -->\n| C1 | C2 |\n| --- | --- |\n| 1 | 2 |\n"
        )

        # Crear un .md previo para verificar que genera .bak
        destino_md = self.tmp / "apuntes" / "Markdown AI" / "Tema_Visual.md"
        tocar(destino_md, "# version antigua")

        # 3. Publicar
        res, corregir, avisos = sc.publicar_uno(pdf, self.config)
        self.assertEqual(res.estado, "CONVERTIDO")
        self.assertEqual(corregir, [])
        self.assertTrue(destino_md.is_file())
        self.assertTrue(destino_md.with_name(destino_md.name + ".bak").is_file())
        self.assertIn("Inicio", destino_md.read_text(encoding="utf-8"))

        # 4. fase2.json actualizado
        fase2 = sc.leer_fase2(self.config)
        item = [p for p in fase2["pdfs"] if Path(p["pdf"]).name == "Tema_Visual.pdf"][0]
        self.assertEqual(item["estado"], "publicado")
        self.assertEqual(item["cobertura"], 99.6)

    def test_b4_publicar_bloquea_por_error_de_lint(self) -> None:
        pdf = tocar(self.tmp / "apuntes" / "Tema_Visual.pdf", "pdf")
        sc.preparar_uno(pdf, self.config)
        trabajo = sc.ruta_trabajo_base(self.config) / sc.nombre_trabajo(pdf)

        # visuales.md con error de lint (mermaid sin tipo valido y falta pág. 5)
        tocar(
            trabajo / "visuales.md",
            "<!-- pág. 2 -->\n```mermaid\n  A --> B\n```\n"
        )
        res, corregir, _ = sc.publicar_uno(pdf, self.config)
        self.assertEqual(res.estado, "ERROR")
        self.assertIn("lint fallo", res.nota)
        self.assertIn(5, corregir)  # Pagina 5 faltante indicada para correccion
        # No se ha publicado en Markdown AI
        self.assertFalse((self.tmp / "apuntes" / "Markdown AI" / "Tema_Visual.md").exists())

    def test_b6_fase2_json_y_mostrar_estado(self) -> None:
        pdf = tocar(self.tmp / "apuntes" / "Tema_Visual.pdf", "pdf")
        sc.preparar_uno(pdf, self.config)

        # Debe mostrar estado correctamente sin error
        buf = io.StringIO()
        with redirect_stdout(buf):
            cod = sc.mostrar_estado(self.config)
        self.assertEqual(cod, 0)
        self.assertIn("Estado de Fase 2", buf.getvalue())

    def test_b4_publicar_seco_no_modifica_fase2_en_error(self) -> None:
        pdf = tocar(self.tmp / "apuntes" / "Tema_Visual.pdf", "pdf")
        sc.preparar_uno(pdf, self.config)
        fase2_antes = sc.leer_fase2(self.config)

        # Sin visuales.md, en modo seco no debe mutar fase2.json
        res, _, _ = sc.publicar_uno(pdf, self.config, seco=True)
        self.assertEqual(res.estado, "ERROR")
        fase2_despues = sc.leer_fase2(self.config)
        self.assertEqual(fase2_antes, fase2_despues)

    def test_a2_archivar_incluye_revisar_md(self) -> None:
        pdf = tocar(self.tmp / "Doc2.pdf", "contenido 1")
        trabajo = self.tmp / "trabajo" / "Doc2-1234"
        trabajo.mkdir(parents=True)
        st = pdf.stat()
        resumen = trabajo / "resumen.json"
        resumen.write_text(json.dumps({"firma": {"tam": st.st_size, "mtime": int(st.st_mtime)}}), encoding="utf-8")
        rev = tocar(trabajo / "revisar.md", "# revisar")
        pdf.write_text("contenido modificado", encoding="utf-8")
        destino = sc.archivar_si_cambio(pdf, trabajo)
        self.assertIsNotNone(destino)
        self.assertFalse(rev.exists())
        self.assertTrue((destino / "revisar.md").is_file())


class TestFase2Mejoras(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.skill_dir = crear_skill_simulada(self.tmp / "skill")
        self._env_patch = mock.patch.dict(os.environ, {"PDF2MD_SKILL": str(self.skill_dir)})
        self._env_patch.start()
        self.addCleanup(self._env_patch.stop)

        self.config = sc.leer_config(Path("no-existe.json"))
        self.config["trabajo"] = str(self.tmp / "trabajo")
        self.config["raices"] = {"TEST": str(self.tmp / "apuntes")}
        self.config["conversion"]["sobrescribir_con_bak"] = True

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_publicar_uno_y_todos_con_visuales_troceados(self) -> None:
        pdf = tocar(self.tmp / "apuntes" / "Tema_Visual.pdf", "pdf")
        sc.preparar_uno(pdf, self.config)
        trabajo = sc.ruta_trabajo_base(self.config) / sc.nombre_trabajo(pdf)

        # Solo visuales-01.md y visuales-02.md (sin visuales.md) + respaldo ignorado
        vis1 = tocar(
            trabajo / "visuales-01.md",
            "<!-- pág. 2 -->\n```mermaid\nflowchart TD\n  A[\"Inicio\"] --> B[\"Fin\"]\n```\n",
        )
        vis2 = tocar(
            trabajo / "visuales-02.md",
            "<!-- pág. 5 -->\n| C1 | C2 |\n| --- | --- |\n| 1 | 2 |\n",
        )
        tocar(trabajo / "visuales-01.bak.md", "<!-- pág. 2 -->\nRESPALDO_IGNORADO\n")

        res, corregir, _ = sc.publicar_uno(pdf, self.config)
        self.assertEqual(res.estado, "CONVERTIDO")
        self.assertEqual(corregir, [])
        destino_md = self.tmp / "apuntes" / "Markdown AI" / "Tema_Visual.md"
        self.assertTrue(destino_md.is_file())
        contenido = destino_md.read_text(encoding="utf-8")
        self.assertIn("Inicio", contenido)
        self.assertIn("| 1 | 2 |", contenido)
        self.assertNotIn("RESPALDO_IGNORADO", contenido)

        # Con destino >= mtime de visuales-02.md, publicar_todos lo salta
        t_md = destino_md.stat().st_mtime
        os.utime(vis1, (t_md - 10, t_md - 10))
        os.utime(vis2, (t_md - 10, t_md - 10))
        res_todos1, _ = sc.publicar_todos(self.config)
        self.assertEqual(len(res_todos1), 1)
        self.assertEqual(res_todos1[0].estado, "SALTADO")

        # Si visuales-02.md es mas reciente que el .md, publicar_todos re-publica
        vis2.write_text("<!-- pág. 5 -->\n| C1 | C2 |\n| --- | --- |\n| 1 | 99 |\n", encoding="utf-8")
        os.utime(vis2, (t_md + 20, t_md + 20))
        res_todos2, _ = sc.publicar_todos(self.config)
        self.assertEqual(len(res_todos2), 1)
        self.assertEqual(res_todos2[0].estado, "CONVERTIDO")
        self.assertIn("| 1 | 99 |", destino_md.read_text(encoding="utf-8"))

    def test_publicar_ignorar_cobertura_respeta_lint_estricto(self) -> None:
        pdf = tocar(self.tmp / "apuntes" / "Tema_Visual_error_cobertura.pdf", "pdf")
        sc.preparar_uno(pdf, self.config)
        trabajo = sc.ruta_trabajo_base(self.config) / sc.nombre_trabajo(pdf)

        tocar(
            trabajo / "visuales.md",
            "<!-- pág. 2 -->\n```mermaid\nflowchart TD\n  A[\"Inicio\"] --> B[\"Fin\"]\n```\n\n"
            "<!-- pág. 5 -->\n| C1 | C2 |\n| --- | --- |\n| 1 | 2 |\n",
        )
        destino_md = self.tmp / "apuntes" / "Markdown AI" / "Tema_Visual_error_cobertura.md"
        tocar(destino_md, "# version previa")

        # 1. Con ignorar_cobertura=False -> bloquea con error_cobertura
        res1, _, _ = sc.publicar_uno(pdf, self.config, ignorar_cobertura=False)
        self.assertEqual(res1.estado, "ERROR")
        fase2_1 = sc.leer_fase2(self.config)
        item1 = [p for p in fase2_1["pdfs"] if Path(p["pdf"]).name == pdf.name][0]
        self.assertEqual(item1["estado"], "error_cobertura")

        # 2. Con ignorar_cobertura=True -> publica con .bak, aviso y registro en fase2.json
        res2, corregir2, avisos2 = sc.publicar_uno(pdf, self.config, ignorar_cobertura=True)
        self.assertEqual(res2.estado, "CONVERTIDO")
        self.assertEqual(corregir2, [])
        self.assertTrue(destino_md.with_name(destino_md.name + ".bak").is_file())
        self.assertTrue(any("PUBLICADO CON AVISO" in a for a in avisos2))
        fase2_2 = sc.leer_fase2(self.config)
        item2 = [p for p in fase2_2["pdfs"] if Path(p["pdf"]).name == pdf.name][0]
        self.assertEqual(item2["estado"], "publicado")
        self.assertEqual(item2["cobertura"], 40.0)
        self.assertIn("PUBLICADO CON AVISO", item2.get("error") or "")

        # 3. Con fallo de lint + ignorar_cobertura=True -> sigue bloqueando
        tocar(trabajo / "visuales.md", "<!-- pág. 2 -->\n```mermaid\n  A --> B\n```\n")
        res3, corregir3, _ = sc.publicar_uno(pdf, self.config, ignorar_cobertura=True)
        self.assertEqual(res3.estado, "ERROR")
        self.assertIn("lint fallo", res3.nota)
        self.assertIn(5, corregir3)

    def test_lote_seco_y_ejecucion_respeta_invariantes(self) -> None:
        raiz = self.tmp / "apuntes"
        # Carpeta sin Markdown AI (no debe activarse)
        tocar(raiz / "SinActivar" / "Sin_MD.pdf", "pdf")

        # Carpeta activada ActivaA
        activa_a = raiz / "ActivaA"
        (activa_a / "Markdown AI").mkdir(parents=True, exist_ok=True)
        tocar(activa_a / "Ok.pdf", "pdf")
        tocar(activa_a / "Markdown AI" / "Ok.md", "# Ok\n")
        pdf_offline = tocar(activa_a / "Offline.pdf", "pdf")
        tocar(activa_a / "Revisar.pdf", "pdf")
        md_revisar = tocar(activa_a / "Markdown AI" / "Revisar.md", "<!-- REVISAR pág. 1 -->\nOriginal\n")
        tocar(activa_a / "Falta1.pdf", "pdf texto 1")
        tocar(activa_a / "Falta2.pdf", "pdf texto 2")

        # Carpeta activada ActivaB (filtrada por --carpeta)
        activa_b = raiz / "ActivaB"
        (activa_b / "Markdown AI").mkdir(parents=True, exist_ok=True)
        tocar(activa_b / "Otra.pdf", "pdf texto 3")

        def fake_offline(ruta: Path) -> bool:
            return ruta.name == pdf_offline.name

        with mock.patch("sincronizar.es_offline", side_effect=fake_offline):
            # 1. Modo seco con filtro y limite
            datos_seco = sc.ejecutar_lote([raiz], self.config, filtro="ActivaA", limite=1, seco=True)
            self.assertEqual(datos_seco["resumen"]["fuera_de_alcance_sin_activar"], 1)
            self.assertEqual(datos_seco["resumen"]["bloqueados"], 1)
            self.assertEqual(datos_seco["bloqueados"][0]["estado"], "OFFLINE")
            self.assertEqual(datos_seco["resumen"]["revisar_md"], 1)
            self.assertEqual(datos_seco["resumen"]["omitidos_por_limite"], 1)
            self.assertEqual(len(datos_seco["items"]), 1)
            self.assertFalse((self.tmp / "trabajo").exists())
            self.assertFalse(sc.ruta_fase2(self.config).exists())
            self.assertFalse((activa_a / "Markdown AI" / "Falta1.md").exists())
            self.assertFalse((raiz / "SinActivar" / "Markdown AI").exists())

            # 2. Sembrar historico en fase2.json y ejecutar lote real (limite=1)
            historico_pdf = str(raiz / "Historico" / "Previo.pdf")
            sc.guardar_fase2(
                {
                    "modelo_visual": "test",
                    "fecha": "2026-01-01T00:00:00",
                    "pdfs": [{"pdf": historico_pdf, "estado": "preparado"}],
                },
                self.config,
            )
            datos_real = sc.ejecutar_lote([raiz], self.config, filtro="ActivaA", limite=1, seco=False)
            self.assertEqual(len(datos_real["items"]), 1)
            item = datos_real["items"][0]
            self.assertEqual(Path(item["pdf"]).name, "Falta1.pdf")
            self.assertEqual(item["estado"], "publicado")
            self.assertEqual(item["cobertura"], 99.6)
            self.assertTrue((activa_a / "Markdown AI" / "Falta1.md").is_file())
            self.assertFalse((activa_a / "Markdown AI" / "Falta2.md").exists())
            self.assertFalse((activa_b / "Markdown AI" / "Otra.md").exists())
            self.assertFalse((raiz / "SinActivar" / "Markdown AI").exists())
            self.assertEqual(md_revisar.read_text(encoding="utf-8"), "<!-- REVISAR pág. 1 -->\nOriginal\n")

            # No mezcla historico en datos_real["items"], pero lo conserva en fase2.json
            self.assertNotIn(historico_pdf, [it["pdf"] for it in datos_real["items"]])
            fase2 = sc.leer_fase2(self.config)
            self.assertIn(historico_pdf, [it["pdf"] for it in fase2["pdfs"]])

    def test_preparar_uno_no_duplica_preparar_y_detecta_visual_directo(self) -> None:
        # 1. Solo texto: preparar_pdf.py se llama 1 sola vez y se guarda cobertura
        pdf_texto = tocar(self.tmp / "apuntes" / "Solo_Texto.pdf", "pdf texto")
        with mock.patch("sincronizar.correr", wraps=sc.correr) as spy_correr:
            res_txt = sc.preparar_uno(pdf_texto, self.config)
        llamadas_preparar = [
            c for c in spy_correr.call_args_list
            if any("preparar_pdf.py" in str(arg) for arg in c.args[0])
        ]
        self.assertEqual(len(llamadas_preparar), 1)
        self.assertEqual(res_txt["estado"], "publicado")
        self.assertEqual(res_txt["cobertura"], 99.6)

        # 2. Deteccion de modo_visual_directo segun resumen.json
        preparar_py = self.skill_dir / "scripts" / "preparar_pdf.py"

        def configurar_mock_resumen(resumen_extra: dict) -> None:
            preparar_py.write_text(
                f"""# -*- coding: utf-8 -*-
import sys, json
from pathlib import Path
pdf = Path(sys.argv[1])
trabajo = Path(sys.argv[2])
trabajo.mkdir(parents=True, exist_ok=True)
(trabajo / "borrador.md").write_text("# T\\n<!-- REVISAR pág. 2 | motivos=grafico -->\\n", encoding="utf-8")
st = pdf.stat()
datos = {{"firma": {{"tam": st.st_size, "mtime": int(st.st_mtime)}}}}
datos.update({repr(resumen_extra)})
(trabajo / "resumen.json").write_text(json.dumps(datos), encoding="utf-8")
""",
                encoding="utf-8",
            )

        # Caso A: capa_de_texto=False -> modo_visual_directo=True (esquema real)
        configurar_mock_resumen({
            "capa_de_texto": False,
            "paginas": 5,
            "paginas_a_revisar_visualmente": [1],
            "paginas_tabla": [],
        })
        pdf_escaneado = tocar(self.tmp / "apuntes" / "Escaneado.pdf", "pdf")
        res_a = sc.preparar_uno(pdf_escaneado, self.config)
        self.assertTrue(res_a["modo_visual_directo"])
        self.assertEqual(res_a["motivo_visual_directo"], "sin capa de texto")

        # Caso B: mayoria de renders -> modo_visual_directo=True (esquema real)
        configurar_mock_resumen({
            "capa_de_texto": True,
            "paginas": 4,
            "paginas_a_revisar_visualmente": [1, 2],
            "paginas_tabla": [3],
        })
        pdf_mayoria = tocar(self.tmp / "apuntes" / "Mayoria_Render.pdf", "pdf")
        res_b = sc.preparar_uno(pdf_mayoria, self.config)
        self.assertTrue(res_b["modo_visual_directo"])
        self.assertIn("2/4", res_b["motivo_visual_directo"])
        self.assertEqual(res_b["tablas"], [3])

        # Caso B2: fallback legacy (paginas_render / tablas)
        configurar_mock_resumen({
            "capa_de_texto": True,
            "paginas": 4,
            "paginas_render": [1, 2],
            "tablas": [4],
        })
        pdf_legacy = tocar(self.tmp / "apuntes" / "Legacy_Render.pdf", "pdf")
        res_b2 = sc.preparar_uno(pdf_legacy, self.config)
        self.assertTrue(res_b2["modo_visual_directo"])
        self.assertEqual(res_b2["tablas"], [4])

        # Caso C: textual -> modo_visual_directo=False
        configurar_mock_resumen({
            "capa_de_texto": True,
            "paginas": 10,
            "paginas_a_revisar_visualmente": [2],
            "paginas_tabla": [],
        })
        pdf_textual = tocar(self.tmp / "apuntes" / "Textual_Visual.pdf", "pdf")
        res_c = sc.preparar_uno(pdf_textual, self.config)
        self.assertFalse(res_c["modo_visual_directo"])
        self.assertIsNone(res_c["motivo_visual_directo"])

    def test_regresiones_offline_seco_corrupt_y_traversal(self) -> None:
        pdf = tocar(self.tmp / "apuntes" / "Tema_Visual.pdf", "pdf")
        destino_md = self.tmp / "apuntes" / "Markdown AI" / "Tema_Visual.md"

        # 1. es_offline en ruta inexistente devuelve False
        self.assertFalse(sc.es_offline(self.tmp / "no-existe-nunca.pdf"))

        # 2. Guardas OFFLINE en convertir_uno, preparar_uno y publicar_uno
        with mock.patch("sincronizar.es_offline", return_value=True):
            self.assertEqual(sc.convertir_uno(pdf, destino_md, self.config).estado, "BLOQUEADO")
            self.assertEqual(sc.preparar_uno(pdf, self.config)["estado"], "bloqueado")
            res_pub, _, _ = sc.publicar_uno(pdf, self.config)
            self.assertEqual(res_pub.estado, "BLOQUEADO")

        # 3. --publicar --seco no crea ni modifica trabajo/final.md
        sc.preparar_uno(pdf, self.config)
        trabajo = sc.ruta_trabajo_base(self.config) / sc.nombre_trabajo(pdf)
        tocar(
            trabajo / "visuales.md",
            "<!-- pág. 2 -->\nTexto p2\n\n<!-- pág. 5 -->\nTexto p5\n",
        )
        final = trabajo / "final.md"
        self.assertFalse(final.exists())
        res_seco, _, _ = sc.publicar_uno(pdf, self.config, seco=True)
        self.assertEqual(res_seco.estado, "PENDIENTE")
        self.assertFalse(final.exists())

        # 4. render_rel traversal fuera de trabajo no se acepta
        borrador_malo = "<!-- REVISAR pág. 2 | motivos=grafico | ../../secreto.png -->\nTexto\n<!-- /REVISAR -->\n"
        tocar(self.tmp / "secreto.png", "no")
        bloques = sc.extraer_contexto_y_bloques(borrador_malo, {2}, trabajo)
        self.assertIsNone(bloques[2]["render"])

        # 5. fase2.json corrupto se aparta como .corrupt-* y avisa en stderr
        f2 = sc.ruta_fase2(self.config)
        f2.parent.mkdir(parents=True, exist_ok=True)
        f2.write_text("{corrupto", encoding="utf-8")
        err = io.StringIO()
        with redirect_stderr(err):
            datos = sc.leer_fase2(self.config)
        self.assertEqual(datos["pdfs"], [])
        self.assertIn("corrupto", err.getvalue().lower())
        self.assertTrue(list(f2.parent.glob("fase2.json.corrupt-*")))

    def test_regresiones_cli_y_json(self) -> None:
        raiz = self.tmp / "apuntes_cli"
        (raiz / "Markdown AI").mkdir(parents=True, exist_ok=True)
        tocar(raiz / "Uno.pdf", "pdf")

        # --publicar sin ruta ni --todos falla
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            sc.main(["--publicar"])

        # --limite negativo falla
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            sc.main(["--nuevos", str(raiz), "--limite", "-1"])

        # --auditar --json produce JSON puro en stdout (Informe va a stderr)
        out = io.StringIO()
        err = io.StringIO()
        cfg = dict(self.config, informes=str(self.tmp / "informes"))
        with mock.patch("sincronizar.leer_config", return_value=cfg), redirect_stdout(out), redirect_stderr(err):
            rc = sc.main(["--auditar", str(raiz), "--sin-paginas", "--json"])
        self.assertEqual(rc, 0)
        parsed = json.loads(out.getvalue())
        self.assertEqual(parsed["totales"]["pdfs"], 1)
        self.assertIn("Informe:", err.getvalue())

        # --nuevos --escribir --json escribe la cola y mantiene JSON valido en stdout
        cola_path = self.tmp / "cola_test.txt"
        cfg["cola"] = str(cola_path)
        out2 = io.StringIO()
        with (
            mock.patch("sincronizar.leer_config", return_value=cfg),
            mock.patch("sincronizar.ruta_cola", return_value=cola_path),
            redirect_stdout(out2),
        ):
            rc2 = sc.main(["--nuevos", str(raiz), "--escribir", "--json"])
        self.assertEqual(rc2, 0)
        parsed2 = json.loads(out2.getvalue())
        self.assertIsInstance(parsed2, list)
        self.assertTrue(cola_path.is_file())


if __name__ == "__main__":
    unittest.main()
