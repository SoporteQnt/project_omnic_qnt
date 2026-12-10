"""CLAUDE.md se lee en cada mensaje de cada sesión de Claude Code.

Si crece, cada mensaje cuesta más tokens a los dos desarrolladores (llegó a 62.000
caracteres, ~18.000 tokens por mensaje). El detalle de cada módulo va en su
docs/*.md; CLAUDE.md queda como índice con las reglas que no se pueden romper.

    python -m unittest tests.test_claude_md -v
"""
import pathlib
import re
import unittest

LIMITE_CARACTERES = 25_000
RAIZ = pathlib.Path(__file__).resolve().parent.parent


class TestClaudeMd(unittest.TestCase):
    def setUp(self):
        self.texto = (RAIZ / "CLAUDE.md").read_text(encoding="utf-8")

    def test_no_pasa_el_limite(self):
        tamano = len(self.texto)
        self.assertLessEqual(
            tamano, LIMITE_CARACTERES,
            f"CLAUDE.md tiene {tamano:,} caracteres (límite {LIMITE_CARACTERES:,}). "
            "Pasa el detalle al docs/*.md del módulo y deja 1–2 líneas en CLAUDE.md.",
        )

    def test_los_docs_citados_existen(self):
        citados = set(re.findall(r"docs/([\w\-]+\.md)", self.texto))
        faltan = sorted(n for n in citados if not (RAIZ / "docs" / n).exists())
        self.assertEqual(faltan, [], f"CLAUDE.md cita docs que no existen: {faltan}")


if __name__ == "__main__":
    unittest.main()
