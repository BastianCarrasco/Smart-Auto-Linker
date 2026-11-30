"""
Procesador de Normativa Técnica (Decreto 49 / OGUC)
====================================================
Extrae, segmenta y estructura los artículos de los PDFs normativos para
su posterior indexación en ChromaDB y Neo4j.

Salida: lista de artículos con estructura:
  {
    "id_articulo":        "D49-Art5.1",
    "fuente":             "Decreto_49",
    "tipo_elemento":      "IfcWall",
    "parametro_regulado": "grosor_minimo",
    "texto":              "Texto completo del artículo...",
    "pagina":             5,
    "capitulo":           "Título II - Condiciones de Habitabilidad"
  }

Si no hay PDFs disponibles, devuelve artículos de ejemplo (mock data)
que cubren los casos más representativos del Decreto 49 y la OGUC.
"""

import json
import logging
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import config

log = logging.getLogger(__name__)

# Importaciones opcionales de librerías PDF
try:
    import pdfplumber
    PDFPLUMBER_AVAILABLE = True
except ImportError:
    PDFPLUMBER_AVAILABLE = False

try:
    import fitz  # PyMuPDF
    PYMUPDF_AVAILABLE = True
except ImportError:
    PYMUPDF_AVAILABLE = False


# ---------------------------------------------------------------------------
# Mapeo semántico: palabras clave → clase IFC y parámetro regulado
# ---------------------------------------------------------------------------

KEYWORD_TO_IFC_CLASS: dict[str, str] = {
    "muro":       "IfcWall",
    "tabique":    "IfcWall",
    "pared":      "IfcWall",
    "losa":       "IfcSlab",
    "piso":       "IfcSlab",
    "techo":      "IfcRoof",
    "cubierta":   "IfcRoof",
    "columna":    "IfcColumn",
    "pilar":      "IfcColumn",
    "viga":       "IfcBeam",
    "ventana":    "IfcWindow",
    "puerta":     "IfcDoor",
    "escalera":   "IfcStair",
    "recinto":    "IfcSpace",
    "habitación": "IfcSpace",
    "dormitorio": "IfcSpace",
    "baño":       "IfcSpace",
    "cocina":     "IfcSpace",
    "espacio":    "IfcSpace",
}

KEYWORD_TO_PARAMETRO: dict[str, str] = {
    "grosor":        "grosor_minimo",
    "espesor":       "espesor_minimo",
    "altura":        "altura_libre_minima",
    "alto":          "altura_libre_minima",
    "área":          "area_minima",
    "superficie":    "area_minima",
    "resistencia":   "resistencia_estructural",
    "carga":         "carga_admisible",
    "iluminación":   "iluminacion_natural",
    "ventilación":   "ventilacion",
    "aislación":     "aislacion_termica",
    "transmitancia": "transmitancia_termica",
    "incendio":      "resistencia_al_fuego",
    "separación":    "distancia_minima",
}


def _detect_ifc_class(text: str) -> str:
    """Detecta la clase IFC correspondiente buscando palabras clave en el texto."""
    text_lower = text.lower()
    for keyword, ifc_class in KEYWORD_TO_IFC_CLASS.items():
        if keyword in text_lower:
            return ifc_class
    return "General"


def _detect_parametro(text: str) -> str:
    """Detecta el parámetro regulado buscando palabras clave en el texto."""
    text_lower = text.lower()
    for keyword, param in KEYWORD_TO_PARAMETRO.items():
        if keyword in text_lower:
            return param
    return "general"


# ---------------------------------------------------------------------------
# Extracción de texto desde PDF
# ---------------------------------------------------------------------------

def _extract_text_pdfplumber(pdf_path: str) -> list[tuple[int, str]]:
    """Extrae texto página a página usando pdfplumber."""
    pages = []
    with pdfplumber.open(pdf_path) as pdf:
        for i, page in enumerate(pdf.pages, 1):
            text = page.extract_text() or ""
            pages.append((i, text))
    return pages


def _extract_text_pymupdf(pdf_path: str) -> list[tuple[int, str]]:
    """Extrae texto página a página usando PyMuPDF (fitz)."""
    pages = []
    doc = fitz.open(pdf_path)
    for i, page in enumerate(doc, 1):
        pages.append((i, page.get_text("text")))
    doc.close()
    return pages


def extract_pdf_text(pdf_path: str) -> list[tuple[int, str]]:
    """
    Extrae texto de un PDF página a página.
    Usa pdfplumber si está disponible; si no, PyMuPDF.

    Returns:
        Lista de tuplas (número_página, texto).

    Raises:
        ImportError: si ninguna librería PDF está disponible.
    """
    if PDFPLUMBER_AVAILABLE:
        return _extract_text_pdfplumber(pdf_path)
    elif PYMUPDF_AVAILABLE:
        return _extract_text_pymupdf(pdf_path)
    else:
        raise ImportError(
            "Instala pdfplumber o PyMuPDF: pip install pdfplumber PyMuPDF"
        )


# ---------------------------------------------------------------------------
# Segmentación en artículos
# ---------------------------------------------------------------------------

ARTICLE_PATTERNS = [
    # El [°ºª]? opcional antes del delimitador cubre el formato con signo
    # ordinal pegado al número ("ARTÍCULO 5°.", usado por Decreto 49), que
    # sin él no calzaba: "5°" no es capturado por \d+[\w\.]* (° no es \w
    # ni '.'), y luego el delimitador [\.:\-\s] exigido no encontraba nada
    # que matchear justo después porque el siguiente caracter era el propio
    # "°" (ver ticket: Decreto_49.pdf producía 0 artículos).
    re.compile(r"(?:Artículo|Artículo\s+N[°º]?)\s*(\d+[\w\.]*)[°ºª]?[\.:\-\s]", re.IGNORECASE),
    re.compile(r"Art\.\s*(\d+[\w\.]*)[°ºª]?[\.:\-\s]", re.IGNORECASE),
    re.compile(r"§\s*(\d+[\w\.]*)[°ºª]?[\.:\-\s]"),
]

CHAPTER_PATTERN = re.compile(
    r"(?:Título|Capítulo|Párrafo)\s+(?:[IVXLCDM]+|\d+)[^\n]{0,80}",
    re.IGNORECASE,
)


def _fuente_prefix(fuente: str) -> str:
    """Devuelve el prefijo corto para IDs de artículos según la fuente."""
    mapping = {"Decreto_49": "D49", "OGUC": "OGUC"}
    return mapping.get(fuente, fuente[:4].upper())


def _build_article(art_id: str, text: str, pagina: int, capitulo: str, fuente: str) -> dict:
    """Construye el dict canónico de un artículo normativo."""
    return {
        "id_articulo":        art_id,
        "fuente":             fuente,
        "tipo_elemento":      _detect_ifc_class(text),
        "parametro_regulado": _detect_parametro(text),
        "texto":              text,
        "pagina":             pagina,
        "capitulo":           capitulo,
    }


def _split_into_articles(pages: list[tuple[int, str]], fuente: str) -> list[dict]:
    """
    Segmenta el texto extraído de un PDF en artículos individuales.
    Estrategia: detectar marcadores de artículo; el texto entre dos marcadores
    es el contenido del artículo anterior.
    """
    articles = []
    current_art_id  = None
    current_text:list[str] = []
    current_page    = 1
    current_chapter = ""

    for page_num, page_text in pages:
        for line in page_text.split("\n"):
            line = line.strip()
            if not line:
                continue

            # Detectar capítulo/título
            if CHAPTER_PATTERN.match(line):
                current_chapter = line[:100]
                continue

            # Detectar inicio de artículo
            art_id = None
            for pattern in ARTICLE_PATTERNS:
                m = pattern.match(line)
                if m:
                    art_id = m.group(1)
                    break

            if art_id:
                # Guardar artículo anterior si tiene contenido suficiente
                if current_art_id and current_text:
                    text_full = " ".join(current_text).strip()
                    if len(text_full) > 20:
                        articles.append(_build_article(
                            current_art_id, text_full,
                            current_page, current_chapter, fuente
                        ))
                # Iniciar nuevo artículo
                current_art_id = f"{_fuente_prefix(fuente)}-Art{art_id}"
                current_text   = [line]
                current_page   = page_num
            else:
                if current_art_id:
                    current_text.append(line)

    # Procesar último artículo
    if current_art_id and current_text:
        text_full = " ".join(current_text).strip()
        if len(text_full) > 20:
            articles.append(_build_article(
                current_art_id, text_full,
                current_page, current_chapter, fuente
            ))

    return articles


# ---------------------------------------------------------------------------
# Entry point: procesar directorio de normativa
# ---------------------------------------------------------------------------

def process_normativa_dir(
    normativa_dir: str = config.NORMATIVA_DIR,
    out_path: str = config.NORMATIVA_JSON,
) -> list[dict]:
    """
    Procesa todos los PDFs en el directorio de normativa.
    El nombre del archivo (sin extensión) se usa como fuente
    (ej: 'Decreto_49.pdf' → fuente='Decreto_49').

    Si no hay PDFs disponibles, devuelve artículos de ejemplo (mock data).

    Returns:
        Lista de artículos normativos estructurados.
    """
    if not os.path.exists(normativa_dir):
        log.warning(f"Directorio de normativa no encontrado: {normativa_dir}")
        log.info("Usando artículos de ejemplo. Coloca PDFs en data/raw/normativa/")
        return _get_mock_articulos(out_path)

    pdf_files = [f for f in os.listdir(normativa_dir) if f.lower().endswith(".pdf")]
    if not pdf_files:
        log.warning("No hay PDFs en el directorio de normativa. Usando mock data.")
        return _get_mock_articulos(out_path)

    all_articles: list[dict] = []
    for pdf_file in pdf_files:
        fuente   = os.path.splitext(pdf_file)[0]
        pdf_path = os.path.join(normativa_dir, pdf_file)
        log.info(f"Procesando: {pdf_file} (fuente: {fuente})")
        try:
            pages    = extract_pdf_text(pdf_path)
            articles = _split_into_articles(pages, fuente)
            log.info(f"  → {len(articles)} artículos extraídos")
            all_articles.extend(articles)
        except Exception as e:
            log.error(f"  Error procesando {pdf_file}: {e}")

    # Garantizar IDs únicos: el mismo número de artículo puede aparecer varias
    # veces en un PDF (referencias cruzadas, encabezados repetidos). ChromaDB y
    # los constraints de Neo4j exigen id_articulo único, así que se desambigua
    # con un sufijo incremental sin descartar ningún segmento extraído.
    seen_ids: dict[str, int] = {}
    n_dup = 0
    for art in all_articles:
        base = art["id_articulo"]
        if base in seen_ids:
            seen_ids[base] += 1
            art["id_articulo"] = f"{base}#{seen_ids[base]}"
            n_dup += 1
        else:
            seen_ids[base] = 1
    if n_dup:
        log.info(f"  {n_dup} IDs de artículo duplicados desambiguados con sufijo")

    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(all_articles, f, ensure_ascii=False, indent=2)
    log.info(f"Normativa guardada: {out_path} ({len(all_articles)} artículos)")
    return all_articles


# ---------------------------------------------------------------------------
# Mock data: artículos representativos del Decreto 49 y OGUC
# ---------------------------------------------------------------------------

def _get_mock_articulos(out_path: str) -> list[dict]:
    """
    Genera artículos representativos del Decreto 49 y OGUC para pruebas.
    Reemplazar con PDFs reales cuando estén disponibles.
    """
    articulos = [
        # -- Muros --
        {"id_articulo": "D49-Art5.1", "fuente": "Decreto_49",
         "tipo_elemento": "IfcWall", "parametro_regulado": "grosor_minimo",
         "texto": "Los muros de carga de hormigón armado deben tener un grosor mínimo de 15 centímetros (0.15m). Para muros no estructurales el grosor mínimo es de 9 centímetros.",
         "pagina": 12, "capitulo": "Título II - Condiciones de Seguridad Estructural"},

        {"id_articulo": "D49-Art5.2", "fuente": "Decreto_49",
         "tipo_elemento": "IfcWall", "parametro_regulado": "resistencia_al_fuego",
         "texto": "Los muros divisorios entre unidades de vivienda deben tener una resistencia al fuego mínima de F-60, certificada según norma NCh 935.",
         "pagina": 13, "capitulo": "Título II - Condiciones de Seguridad Estructural"},

        {"id_articulo": "D49-Art5.3", "fuente": "Decreto_49",
         "tipo_elemento": "IfcWall", "parametro_regulado": "aislacion_termica",
         "texto": "Los muros exteriores deben cumplir con una transmitancia térmica máxima de 1.9 W/m²K para la zona climática correspondiente.",
         "pagina": 14, "capitulo": "Título III - Condiciones de Habitabilidad"},

        # -- Losas --
        {"id_articulo": "D49-Art6.1", "fuente": "Decreto_49",
         "tipo_elemento": "IfcSlab", "parametro_regulado": "espesor_minimo",
         "texto": "Las losas de hormigón armado deben tener un espesor mínimo de 12 centímetros (0.12m) para vanos de hasta 4 metros. Para vanos mayores se aplicará cálculo estructural.",
         "pagina": 18, "capitulo": "Título II - Condiciones de Seguridad Estructural"},

        {"id_articulo": "D49-Art6.2", "fuente": "Decreto_49",
         "tipo_elemento": "IfcSlab", "parametro_regulado": "aislacion_termica",
         "texto": "Las losas de entretecho en contacto con el exterior deben tener una transmitancia térmica máxima de 0.59 W/m²K.",
         "pagina": 19, "capitulo": "Título III - Condiciones de Habitabilidad"},

        # -- Recintos / Espacios --
        {"id_articulo": "D49-Art4.1", "fuente": "Decreto_49",
         "tipo_elemento": "IfcSpace", "parametro_regulado": "altura_libre_minima",
         "texto": "La altura libre mínima de los recintos habitables será de 2.30 metros. Para baños, cocinas y distribuidores se admite una altura mínima de 2.10 metros.",
         "pagina": 8, "capitulo": "Título II - Condiciones Generales de los Recintos"},

        {"id_articulo": "D49-Art4.2", "fuente": "Decreto_49",
         "tipo_elemento": "IfcSpace", "parametro_regulado": "area_minima",
         "texto": "El dormitorio principal tendrá una superficie mínima de 12 m². Los dormitorios secundarios tendrán una superficie mínima de 8 m². El estar comedor tendrá una superficie mínima de 16 m².",
         "pagina": 9, "capitulo": "Título II - Condiciones Generales de los Recintos"},

        {"id_articulo": "D49-Art4.3", "fuente": "Decreto_49",
         "tipo_elemento": "IfcSpace", "parametro_regulado": "iluminacion_natural",
         "texto": "Todo recinto habitable debe contar con iluminación natural directa. La superficie de ventanas no será inferior al 10% de la superficie del recinto.",
         "pagina": 10, "capitulo": "Título III - Condiciones de Habitabilidad"},

        # -- Ventanas --
        {"id_articulo": "D49-Art8.1", "fuente": "Decreto_49",
         "tipo_elemento": "IfcWindow", "parametro_regulado": "area_minima",
         "texto": "Las ventanas en dormitorios tendrán una superficie mínima de 1.0 m² y en estar-comedor de 1.5 m². Se garantizará ventilación cruzada en los recintos principales.",
         "pagina": 22, "capitulo": "Título III - Condiciones de Habitabilidad"},

        # -- Escaleras --
        {"id_articulo": "D49-Art9.1", "fuente": "Decreto_49",
         "tipo_elemento": "IfcStair", "parametro_regulado": "grosor_minimo",
         "texto": "Las escaleras interiores de viviendas tendrán un ancho mínimo libre de 0.90 metros. La huella mínima será de 0.25m y la contrahuella máxima de 0.21m.",
         "pagina": 25, "capitulo": "Título II - Circulaciones Verticales"},

        # -- Puertas --
        {"id_articulo": "D49-Art10.1", "fuente": "Decreto_49",
         "tipo_elemento": "IfcDoor", "parametro_regulado": "altura_libre_minima",
         "texto": "Las puertas de acceso a recintos habitables tendrán un ancho libre mínimo de 0.80m y una altura libre mínima de 2.00m.",
         "pagina": 27, "capitulo": "Título II - Accesos"},

        # -- OGUC --
        {"id_articulo": "OGUC-Art4.1.1", "fuente": "OGUC",
         "tipo_elemento": "IfcWall", "parametro_regulado": "distancia_minima",
         "texto": "Los muros medianeros no podrán tener vanos que permitan visuales hacia el predio vecino a menos de 2 metros de la línea de deslinde.",
         "pagina": 45, "capitulo": "Capítulo 4 - Normas de Edificación"},

        {"id_articulo": "OGUC-Art4.1.7", "fuente": "OGUC",
         "tipo_elemento": "IfcBuildingStorey", "parametro_regulado": "altura_libre_minima",
         "texto": "La altura máxima de los pisos y la altura libre entre piso y techo se calculará según la zonificación definida en el Plan Regulador Comunal.",
         "pagina": 50, "capitulo": "Capítulo 4 - Normas de Edificación"},

        {"id_articulo": "OGUC-Art4.1.10", "fuente": "OGUC",
         "tipo_elemento": "IfcColumn", "parametro_regulado": "resistencia_estructural",
         "texto": "Los pilares y columnas de hormigón armado deben ser diseñados según norma NCh 430 considerando las cargas sísmicas de la zona correspondiente.",
         "pagina": 55, "capitulo": "Capítulo 4 - Normas de Edificación"},
    ]

    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(articulos, f, ensure_ascii=False, indent=2)
    log.info(f"Mock normativa guardada: {out_path} ({len(articulos)} artículos)")
    return articulos


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    arts = process_normativa_dir()
    print(f"\n{len(arts)} artículos procesados")
    for a in arts[:3]:
        print(f"  {a['id_articulo']} [{a['tipo_elemento']}] - {a['parametro_regulado']}")
        print(f"    {a['texto'][:100]}...")
