#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""pdf2md - Auditoría y sincronización de apuntes PDF -> Markdown AI/IA.

Fachada compatible sobre el paquete modular `pdf2md/`.

Uso rápido:
    python sincronizar.py --diagnostico
    python sincronizar.py --nuevos [RAIZ] [--escribir]
    python sincronizar.py --pendientes [COLA] [--ejecutar]
    python sincronizar.py --preparar [COLA]
    python sincronizar.py --lote [RAIZ] [--json]
    python sincronizar.py --estado [--json]
    python sincronizar.py --publicar <PDF|--todos>
    python sincronizar.py --referencia <PDF...> [--motivo TEXTO]
    python sincronizar.py --auditar [RAIZ]
    python sincronizar.py --sincronizar [RAIZ] [--carpeta FILTRO] [--clave]
"""
from __future__ import annotations

from pdf2md import *  # noqa: F401, F403
from pdf2md.auditoria import _AMBIGUAS_AVISADAS  # noqa: F401
from pdf2md.cli import diagnostico, main, resolver_raiz  # noqa: F401
from pdf2md.fase2 import (  # noqa: F401
    _fusionar_en_fase2,
    _parsear_salida_cobertura,
    _preparar_en_lote,
)
from pdf2md.lint import (  # noqa: F401
    _actualizar_fence,
    _quitar_comentario_mermaid,
)
from pdf2md.referencia import (  # noqa: F401
    _escapar_yaml,
    _neutralizar_comentarios_html,
)

if __name__ == "__main__":
    raise SystemExit(main())
