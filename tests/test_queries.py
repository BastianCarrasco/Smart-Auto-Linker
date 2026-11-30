"""
Tests básicos – Smart Auto-Linker (Neo4j + ChromaDB edition)
=============================================================
Tests unitarios que verifican la lógica de datos sin requerir
Neo4j ni ChromaDB corriendo. Enfocados en:
  - Serialización de objetos BIM a texto (bim_to_text)
  - Parámetros de configuración del sistema
  - Integridad del dataset de demostración
  - Campos obligatorios de artículos normativos

Ejecución:
  pytest tests/test_queries.py -v
  pytest tests/test_queries.py -v --tb=short   # solo errores cortos
"""

import os
import sys
import pytest

# Asegurar que el directorio raíz y src estén en el path
_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_SRC  = os.path.join(_ROOT, "src")
sys.path.insert(0, _ROOT)
sys.path.insert(0, _SRC)

import config
from chroma_store import bim_to_text, normativa_to_text


# ---------------------------------------------------------------------------
# Fixtures compartidos
# ---------------------------------------------------------------------------

@pytest.fixture
def demo_bim_objects() -> list[dict]:
    """Los 10 objetos BIM del dataset de demostración del pipeline."""
    return [
        {"global_id": "1xS3BCk291UvhgP2dvNsgp", "ifc_class": "IfcWall",
         "nombre": "Muro exterior norte", "piso": "Piso 1",
         "propiedades": {"material": "hormigon armado", "grosor": 0.20,
                         "altura": 2.50, "es_exterior": True}},
        {"global_id": "2xS3BCk291UvhgP2dvNsgq", "ifc_class": "IfcWall",
         "nombre": "Tabique interior dormitorio", "piso": "Piso 1",
         "propiedades": {"material": "placa yeso-carton", "grosor": 0.10,
                         "altura": 2.40, "es_exterior": False}},
        {"global_id": "3xS3BCk291UvhgP2dvNsgr", "ifc_class": "IfcSlab",
         "nombre": "Losa de fundacion", "piso": "Piso 0",
         "propiedades": {"material": "hormigon armado", "grosor": 0.15,
                         "area": 65.4}},
        {"global_id": "4xS3BCk291UvhgP2dvNsgs", "ifc_class": "IfcSlab",
         "nombre": "Losa entretecho", "piso": "Piso 1",
         "propiedades": {"material": "hormigon armado", "grosor": 0.12,
                         "area": 60.0, "transmitancia_termica": 0.55}},
        {"global_id": "5xS3BCk291UvhgP2dvNsgt", "ifc_class": "IfcSpace",
         "nombre": "Dormitorio Principal", "piso": "Piso 1",
         "propiedades": {"area": 13.5, "altura": 2.40, "material": ""}},
        {"global_id": "6xS3BCk291UvhgP2dvNsgu", "ifc_class": "IfcSpace",
         "nombre": "Bano", "piso": "Piso 1",
         "propiedades": {"area": 4.8, "altura": 2.20, "material": "ceramica"}},
        {"global_id": "7xS3BCk291UvhgP2dvNsgv", "ifc_class": "IfcWindow",
         "nombre": "Ventana dormitorio", "piso": "Piso 1",
         "propiedades": {"area": 1.2, "altura": 1.0, "grosor": 0.05,
                         "material": "aluminio"}},
        {"global_id": "8xS3BCk291UvhgP2dvNsgw", "ifc_class": "IfcDoor",
         "nombre": "Puerta principal", "piso": "Piso 1",
         "propiedades": {"altura": 2.10, "grosor": 0.04, "material": "madera"}},
        {"global_id": "9xS3BCk291UvhgP2dvNsgx", "ifc_class": "IfcColumn",
         "nombre": "Pilar esquina", "piso": "Piso 1",
         "propiedades": {"material": "hormigon armado", "altura": 2.50,
                         "area": 0.09}},
        {"global_id": "AxS3BCk291UvhgP2dvNsgy", "ifc_class": "IfcStair",
         "nombre": "Escalera interior", "piso": "Piso 1",
         "propiedades": {"material": "hormigon armado", "altura": 2.80,
                         "grosor": 0.95}},
    ]


@pytest.fixture
def demo_articulo() -> dict:
    """Un artículo normativo de ejemplo."""
    return {
        "id_articulo":        "D49-Art5.1",
        "fuente":             "Decreto_49",
        "tipo_elemento":      "IfcWall",
        "parametro_regulado": "grosor_minimo",
        "texto": (
            "Los muros de carga de hormigón armado deben tener un grosor mínimo "
            "de 15 centímetros (0.15m)."
        ),
        "pagina":   12,
        "capitulo": "Título II - Condiciones de Seguridad Estructural",
    }


# ---------------------------------------------------------------------------
# Tests: serialización bim_to_text
# ---------------------------------------------------------------------------

class TestBimToText:
    """Verifica que bim_to_text genera texto descriptivo no vacío."""

    def test_returns_nonempty_string(self, demo_bim_objects):
        for obj in demo_bim_objects:
            text = bim_to_text(obj)
            assert isinstance(text, str), f"bim_to_text debe retornar str, no {type(text)}"
            assert len(text) > 0, f"bim_to_text no debe retornar string vacío para {obj['global_id']}"

    def test_contains_ifc_class(self, demo_bim_objects):
        """El texto debe contener la clase IFC del objeto."""
        for obj in demo_bim_objects:
            text = bim_to_text(obj)
            assert obj["ifc_class"] in text, (
                f"'{obj['ifc_class']}' no encontrado en texto: '{text}'"
            )

    def test_contains_piso(self, demo_bim_objects):
        """El texto debe mencionar el piso del objeto."""
        for obj in demo_bim_objects:
            text = bim_to_text(obj)
            assert obj["piso"] in text, (
                f"'{obj['piso']}' no encontrado en texto: '{text}'"
            )

    def test_contains_material_when_present(self, demo_bim_objects):
        """El texto debe incluir el material si está definido."""
        for obj in demo_bim_objects:
            material = obj["propiedades"].get("material", "")
            if material:
                text = bim_to_text(obj)
                assert material in text, (
                    f"Material '{material}' no encontrado en texto: '{text}'"
                )

    def test_empty_object_does_not_crash(self):
        """bim_to_text no debe fallar con un objeto BIM mínimo."""
        minimal = {"global_id": "TEST001", "ifc_class": "IfcWall",
                   "nombre": "", "piso": "Piso 1", "propiedades": {}}
        text = bim_to_text(minimal)
        assert isinstance(text, str)
        assert len(text) > 0


# ---------------------------------------------------------------------------
# Tests: normativa_to_text
# ---------------------------------------------------------------------------

class TestNormativaToText:
    """Verifica que normativa_to_text genera texto descriptivo no vacío."""

    def test_returns_nonempty_string(self, demo_articulo):
        text = normativa_to_text(demo_articulo)
        assert isinstance(text, str)
        assert len(text) > 0

    def test_contains_id_articulo(self, demo_articulo):
        text = normativa_to_text(demo_articulo)
        assert demo_articulo["id_articulo"] in text

    def test_contains_texto(self, demo_articulo):
        text = normativa_to_text(demo_articulo)
        # Al menos los primeros 50 chars del texto deben estar en el resultado
        assert demo_articulo["texto"][:50] in text


# ---------------------------------------------------------------------------
# Tests: configuración
# ---------------------------------------------------------------------------

class TestConfig:
    """Verifica que los parámetros de configuración son correctos."""

    def test_hybrid_alpha_in_range(self):
        """HYBRID_ALPHA debe estar en [0, 1]."""
        assert 0.0 <= config.HYBRID_ALPHA <= 1.0, (
            f"HYBRID_ALPHA={config.HYBRID_ALPHA} fuera del rango [0, 1]"
        )

    def test_hybrid_theta_in_range(self):
        """HYBRID_THETA debe estar en [0, 1]."""
        assert 0.0 <= config.HYBRID_THETA <= 1.0, (
            f"HYBRID_THETA={config.HYBRID_THETA} fuera del rango [0, 1]"
        )

    def test_hybrid_top_k_positive(self):
        """HYBRID_TOP_K debe ser un entero positivo."""
        assert isinstance(config.HYBRID_TOP_K, int), "HYBRID_TOP_K debe ser int"
        assert config.HYBRID_TOP_K > 0, "HYBRID_TOP_K debe ser > 0"

    def test_score_cumple_greater_than_requiere(self):
        """SCORE_CUMPLE_MIN debe ser mayor que SCORE_REQUIERE_MIN."""
        assert config.SCORE_CUMPLE_MIN > config.SCORE_REQUIERE_MIN, (
            f"SCORE_CUMPLE_MIN ({config.SCORE_CUMPLE_MIN}) debe ser > "
            f"SCORE_REQUIERE_MIN ({config.SCORE_REQUIERE_MIN})"
        )

    def test_score_cumple_in_range(self):
        assert 0.0 < config.SCORE_CUMPLE_MIN <= 1.0

    def test_score_requiere_in_range(self):
        assert 0.0 <= config.SCORE_REQUIERE_MIN < 1.0

    def test_embedding_dim_positive(self):
        assert config.EMBEDDING_DIM > 0, "EMBEDDING_DIM debe ser positivo"

    def test_embedding_model_nonempty(self):
        assert isinstance(config.EMBEDDING_MODEL, str)
        assert len(config.EMBEDDING_MODEL) > 0, "EMBEDDING_MODEL no debe estar vacío"

    def test_ifc_relevant_classes_nonempty(self):
        assert len(config.IFC_RELEVANT_CLASSES) > 0, "IFC_RELEVANT_CLASSES no debe estar vacío"

    def test_ifc_relevant_classes_are_strings(self):
        for cls in config.IFC_RELEVANT_CLASSES:
            assert isinstance(cls, str), f"Clase IFC debe ser str: {cls}"
            assert cls.startswith("Ifc"), f"Clase IFC debe empezar con 'Ifc': {cls}"


# ---------------------------------------------------------------------------
# Tests: dataset de demostración
# ---------------------------------------------------------------------------

class TestDemoData:
    """Verifica la integridad del dataset de demostración."""

    def test_demo_has_10_objects(self, demo_bim_objects):
        assert len(demo_bim_objects) == 10, (
            f"El dataset de demo debe tener 10 objetos, tiene {len(demo_bim_objects)}"
        )

    def test_all_objects_have_global_id(self, demo_bim_objects):
        for obj in demo_bim_objects:
            assert "global_id" in obj, f"Objeto sin global_id: {obj}"
            assert obj["global_id"], "global_id no debe estar vacío"

    def test_all_objects_have_ifc_class(self, demo_bim_objects):
        for obj in demo_bim_objects:
            assert "ifc_class" in obj, f"Objeto sin ifc_class: {obj}"
            assert obj["ifc_class"], "ifc_class no debe estar vacío"

    def test_all_objects_have_propiedades(self, demo_bim_objects):
        for obj in demo_bim_objects:
            assert "propiedades" in obj, f"Objeto sin propiedades: {obj}"
            assert isinstance(obj["propiedades"], dict), (
                f"propiedades debe ser dict en {obj['global_id']}"
            )

    def test_global_ids_are_unique(self, demo_bim_objects):
        ids = [obj["global_id"] for obj in demo_bim_objects]
        assert len(ids) == len(set(ids)), "Los global_id del demo deben ser únicos"

    def test_ifc_classes_are_valid(self, demo_bim_objects):
        for obj in demo_bim_objects:
            assert obj["ifc_class"] in config.IFC_RELEVANT_CLASSES, (
                f"Clase IFC '{obj['ifc_class']}' no está en IFC_RELEVANT_CLASSES"
            )

    def test_all_objects_have_piso(self, demo_bim_objects):
        for obj in demo_bim_objects:
            assert "piso" in obj, f"Objeto sin piso: {obj['global_id']}"
            assert obj["piso"], "piso no debe estar vacío"


# ---------------------------------------------------------------------------
# Tests: campos de artículos normativos
# ---------------------------------------------------------------------------

class TestNormativaFields:
    """Verifica que los artículos normativos tienen los campos obligatorios."""

    _REQUIRED_FIELDS = [
        "id_articulo",
        "fuente",
        "tipo_elemento",
        "parametro_regulado",
        "texto",
        "pagina",
        "capitulo",
    ]

    def test_articulo_has_required_fields(self, demo_articulo):
        for field in self._REQUIRED_FIELDS:
            assert field in demo_articulo, (
                f"Campo obligatorio '{field}' no encontrado en artículo"
            )

    def test_id_articulo_nonempty(self, demo_articulo):
        assert demo_articulo["id_articulo"], "id_articulo no debe estar vacío"

    def test_texto_nonempty(self, demo_articulo):
        assert demo_articulo["texto"], "texto no debe estar vacío"
        assert len(demo_articulo["texto"]) > 20, "texto demasiado corto"

    def test_pagina_is_integer(self, demo_articulo):
        assert isinstance(demo_articulo["pagina"], int), "pagina debe ser int"
        assert demo_articulo["pagina"] > 0, "pagina debe ser > 0"

    def test_tipo_elemento_known_value(self, demo_articulo):
        """tipo_elemento debe ser una clase IFC conocida o 'General'."""
        valid = config.IFC_RELEVANT_CLASSES | {"General"}
        assert demo_articulo["tipo_elemento"] in valid, (
            f"tipo_elemento '{demo_articulo['tipo_elemento']}' no es una clase IFC conocida"
        )

    def test_mock_articulos_all_have_required_fields(self):
        """Verifica que todos los artículos mock del processor tienen los campos requeridos."""
        import tempfile, json
        from normativa_processor import _get_mock_articulos
        with tempfile.TemporaryDirectory() as tmpdir:
            out_path  = os.path.join(tmpdir, "normativa.json")
            articulos = _get_mock_articulos(out_path)
            assert len(articulos) > 0, "El mock debe tener artículos"
            for art in articulos:
                for field in self._REQUIRED_FIELDS:
                    assert field in art, (
                        f"Artículo '{art.get('id_articulo')}' sin campo '{field}'"
                    )


# ---------------------------------------------------------------------------
# Tests: lógica de scoring
# ---------------------------------------------------------------------------

class TestScoringLogic:
    """Verifica la lógica de clasificación de relaciones por score."""

    def test_cumple_threshold(self):
        """Scores >= SCORE_CUMPLE_MIN deben clasificar como CUMPLE_CON."""
        from neo4j_store import REL_CUMPLE_CON, REL_REQUIERE_VERIFICACION

        def classify(score: float) -> str | None:
            if score >= config.SCORE_CUMPLE_MIN:
                return REL_CUMPLE_CON
            elif score >= config.SCORE_REQUIERE_MIN:
                return REL_REQUIERE_VERIFICACION
            return None

        assert classify(0.90) == REL_CUMPLE_CON
        assert classify(config.SCORE_CUMPLE_MIN) == REL_CUMPLE_CON

    def test_requiere_threshold(self):
        from neo4j_store import REL_CUMPLE_CON, REL_REQUIERE_VERIFICACION

        def classify(score: float) -> str | None:
            if score >= config.SCORE_CUMPLE_MIN:
                return REL_CUMPLE_CON
            elif score >= config.SCORE_REQUIERE_MIN:
                return REL_REQUIERE_VERIFICACION
            return None

        assert classify(config.SCORE_REQUIERE_MIN) == REL_REQUIERE_VERIFICACION
        assert classify(config.SCORE_CUMPLE_MIN - 0.01) == REL_REQUIERE_VERIFICACION

    def test_below_requiere_threshold(self):
        from neo4j_store import REL_CUMPLE_CON, REL_REQUIERE_VERIFICACION

        def classify(score: float) -> str | None:
            if score >= config.SCORE_CUMPLE_MIN:
                return REL_CUMPLE_CON
            elif score >= config.SCORE_REQUIERE_MIN:
                return REL_REQUIERE_VERIFICACION
            return None

        assert classify(config.SCORE_REQUIERE_MIN - 0.01) is None
        assert classify(0.0) is None
