"""
Configuración central – Smart Auto-Linker (Neo4j + ChromaDB edition)
=====================================================================
Todas las constantes de configuración para el proyecto.

Variables de entorno reconocidas (se leen desde .env si existe):
  NEO4J_URI          – URI de conexión a Neo4j          (default: bolt://localhost:7687)
  NEO4J_USER         – Usuario Neo4j                    (default: neo4j)
  NEO4J_PASSWORD     – Contraseña Neo4j                 (OBLIGATORIO en producción)
  EMBEDDING_MODEL    – Modelo HuggingFace para embeddings
  OPENAI_API_KEY     – Clave OpenAI (opcional, para RAG con LLM)
  ANTHROPIC_API_KEY  – Clave Anthropic (opcional, para RAG con LLM)
"""

import os

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# ---------------------------------------------------------------------------
# Carga de .env (nunca sobreescribe variables ya definidas en el entorno)
# ---------------------------------------------------------------------------
_env_file = os.path.join(BASE_DIR, ".env")
if os.path.exists(_env_file):
    with open(_env_file, encoding="utf-8") as _f:
        for _line in _f:
            _line = _line.strip()
            if _line and not _line.startswith("#") and "=" in _line:
                _k, _, _v = _line.partition("=")
                os.environ.setdefault(_k.strip(), _v.strip())

# ---------------------------------------------------------------------------
# Rutas de datos
# ---------------------------------------------------------------------------
DATA_DIR      = os.path.join(BASE_DIR, "data")
RAW_DIR       = os.path.join(DATA_DIR, "raw")
PROCESSED_DIR = os.path.join(DATA_DIR, "processed")
NORMATIVA_DIR = os.path.join(RAW_DIR, "normativa")

IFC_FILE       = os.path.join(RAW_DIR, "modelo_casa_cantidades.ifc")
CSV_FILE       = os.path.join(RAW_DIR, "IFC_DATA_DUMP.csv")
BIM_CLEAN_JSON = os.path.join(PROCESSED_DIR, "bim_clean.json")
NORMATIVA_JSON = os.path.join(PROCESSED_DIR, "normativa_articulos.json")

# ---------------------------------------------------------------------------
# Neo4j
# ---------------------------------------------------------------------------
NEO4J_URI      = os.environ.get("NEO4J_URI",      "bolt://localhost:7687")
NEO4J_USER     = os.environ.get("NEO4J_USER",     "neo4j")
NEO4J_PASSWORD = os.environ.get("NEO4J_PASSWORD", "")
NEO4J_DATABASE = os.environ.get("NEO4J_DATABASE", "neo4j")

# ---------------------------------------------------------------------------
# ChromaDB
# ---------------------------------------------------------------------------
CHROMA_PERSIST_DIR      = os.path.join(DATA_DIR, "chroma_db")
CHROMA_BIM_COLLECTION   = "bim_objects"
CHROMA_NORM_COLLECTION  = "normativa_articulos"

# ---------------------------------------------------------------------------
# Modelo de embeddings
# ---------------------------------------------------------------------------
EMBEDDING_MODEL = os.environ.get(
    "EMBEDDING_MODEL",
    "sentence-transformers/paraphrase-multilingual-mpnet-base-v2"
)
EMBEDDING_DIM = 768

# ---------------------------------------------------------------------------
# Búsqueda híbrida
# ---------------------------------------------------------------------------
HYBRID_ALPHA = 0.6    # peso vectorial: score = alpha*vector + (1-alpha)*BM25
HYBRID_TOP_K = 10     # candidatos iniciales en ChromaDB
HYBRID_THETA = 0.45   # umbral mínimo de relevancia final

# ---------------------------------------------------------------------------
# Scores de cumplimiento (usados en Neo4j para clasificar relaciones)
# ---------------------------------------------------------------------------
SCORE_CUMPLE_MIN   = 0.75   # score >= 0.75 → CUMPLE_CON
SCORE_REQUIERE_MIN = 0.45   # score >= 0.45 → REQUIERE_VERIFICACION

# ---------------------------------------------------------------------------
# Clases IFC relevantes para extracción
# ---------------------------------------------------------------------------
IFC_RELEVANT_CLASSES = {
    "IfcWall", "IfcSlab", "IfcColumn", "IfcBeam",
    "IfcRoof", "IfcStair", "IfcDoor", "IfcWindow",
    "IfcSpace", "IfcBuildingStorey",
}

# ---------------------------------------------------------------------------
# Propiedades Revit no estándar a eliminar (ruido)
# ---------------------------------------------------------------------------
REVIT_NOISE_PREFIXES = [
    "Revit_Type_Comments", "Revit_Type_Mark", "Revit_Assembly_Code",
    "Revit_Assembly_Description", "Revit_OmniClass_Number",
    "Revit_OmniClass_Title", "Revit_Type_Image",
]

# Aliases de propiedades (normalización semántica)
PROPERTY_ALIASES = {
    "Width":               "grosor",
    "Thickness":           "grosor",
    "Height":              "altura",
    "Area":                "area",
    "Volume":              "volumen",
    "Material":            "material",
    "LoadBearing":         "carga_estructural",
    "IsExternal":          "es_exterior",
    "ThermalTransmittance":"transmitancia_termica",
}

# ---------------------------------------------------------------------------
# IoT – Supabase PostgreSQL (sensores CleverTrack + Acembee)
# ---------------------------------------------------------------------------
# Las credenciales se configuran en .env. Si no están, el extractor IoT usa
# el snapshot data/processed/sensores_iot_snapshot.json (modo sin conexión).
IOT_SUPABASE_HOST = os.environ.get("IOT_SUPABASE_HOST", "")
IOT_SUPABASE_PORT = int(os.environ.get("IOT_SUPABASE_PORT", "5432"))
IOT_SUPABASE_DB   = os.environ.get("IOT_SUPABASE_DB",   "postgres")
IOT_SUPABASE_USER = os.environ.get("IOT_SUPABASE_USER", "")
IOT_SUPABASE_PASS = os.environ.get("IOT_SUPABASE_PASS", "")
IOT_SNAPSHOT_JSON = os.path.join(PROCESSED_DIR, "sensores_iot_snapshot.json")

# ---------------------------------------------------------------------------
# LLM (opcional – usado en module4_rag_engine)
# ---------------------------------------------------------------------------
OPENAI_API_KEY     = os.environ.get("OPENAI_API_KEY",     "")
ANTHROPIC_API_KEY  = os.environ.get("ANTHROPIC_API_KEY",  "")
