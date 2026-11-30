"""
Módulo 1 – Extractor IFC/CSV (ETL: Extract + Transform)
=========================================================
Extrae metadatos de archivos IFC (via ifcopenshell) o CSV (fallback),
aplica criterios de limpieza semántica y devuelve un dataset limpio.

Si no hay archivos disponibles, devuelve lista vacía; el pipeline principal
usará el dataset de demostración en ese caso.

Criterios de limpieza aplicados:
  1. Eliminar propiedades con valor NULL o vacías.
  2. Eliminar propiedades específicas de Revit no estándar IFC.
  3. Normalizar unidades al SI (metros, m², m³).
  4. Deduplicar propiedades con diferente nombre pero igual semántica.

Clases IFC relevantes filtradas:
  IfcWall, IfcSlab, IfcColumn, IfcBeam, IfcRoof, IfcStair,
  IfcDoor, IfcWindow, IfcSpace, IfcBuildingStorey
"""

import json
import logging
import os
import re
import sys
from typing import Any

import pandas as pd

# Intentar importar ifcopenshell; usar CSV fallback si no está disponible
try:
    import ifcopenshell
    import ifcopenshell.util.element as ifc_util
    IFC_AVAILABLE = True
except ImportError:
    IFC_AVAILABLE = False

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import config

log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constantes de normalización de unidades
# ---------------------------------------------------------------------------

# Fallback usado solo para la ruta CSV, que no trae metadata de unidades
# (el CSV exportado por Revit no declara su unidad de longitud en ninguna
# columna). Para IFC, la unidad real se lee del propio archivo -- ver
# _get_unit_scales() -- en vez de asumir milímetros a ciegas: un
# modelo real (modelo_casa_cantidades.ifc) declara su unidad de longitud
# como CENTI-METRE (IfcSIUnit .CENTI. .METRE.), y asumir milímetros producía
# dimensiones 10x más chicas en los 47 muros del corpus (grosor 15,4 cm real
# leído como 0,0154 m en vez de 0,154 m; altura 213 cm real leído como
# 0,213 m en vez de 2,13 m).
_CSV_FALLBACK_LENGTH_SCALE = 1e-3  # mm -> m

# Prefijos IFC (IfcSIUnit.Prefix) -> factor de escala a metros/m²/m³.
_IFC_LENGTH_PREFIX_TO_M: dict[str | None, float] = {
    None: 1.0,
    "EXA": 1e18, "PETA": 1e15, "TERA": 1e12, "GIGA": 1e9, "MEGA": 1e6,
    "KILO": 1e3, "HECTO": 1e2, "DECA": 1e1,
    "DECI": 1e-1, "CENTI": 1e-2, "MILLI": 1e-3, "MICRO": 1e-6,
    "NANO": 1e-9, "PICO": 1e-12, "FEMTO": 1e-15, "ATTO": 1e-18,
}


def _get_unit_scales(model) -> dict[str, float]:
    """
    Lee LENGTHUNIT, AREAUNIT y VOLUMEUNIT declaradas en
    IfcProject.UnitsInContext y devuelve el factor de escala a m/m²/m³ de
    cada una por separado.

    IFC permite declarar estas tres unidades de forma independiente entre
    sí -- no basta con elevar el factor de longitud al cuadrado/cubo: en
    modelo_casa_cantidades.ifc, LENGTHUNIT es CENTI-METRE (factor 0.01) pero
    AREAUNIT es SQUARE_METRE sin prefijo (factor 1.0, ya en m²). Asumir
    area_scale = length_scale**2 corrompía las áreas reales (ej. una
    ventana de 3.25 m² quedaba en 0.000325 m²).

    Si alguna unidad no se puede determinar, su factor por defecto es 1.0
    (asume que el valor ya está en la unidad SI base) y se registra una
    advertencia -- nunca se asume milímetros/centímetros por defecto.
    """
    scales = {"LENGTHUNIT": 1.0, "AREAUNIT": 1.0, "VOLUMEUNIT": 1.0}
    try:
        projects = model.by_type("IfcProject")
        if not projects:
            log.warning("IFC sin IfcProject: no se pudieron determinar las unidades. Asumiendo SI base (m/m²/m³).")
            return scales
        for unit in projects[0].UnitsInContext.Units:
            unit_type = getattr(unit, "UnitType", None)
            if unit_type not in scales or not unit.is_a("IfcSIUnit"):
                continue
            prefix = unit.Prefix
            factor = _IFC_LENGTH_PREFIX_TO_M.get(prefix)
            if factor is None:
                log.warning(f"Prefijo desconocido para {unit_type}: {prefix!r}. Asumiendo factor 1.0.")
                continue
            # AREAUNIT/VOLUMEUNIT ya son m²/m³ con su propio prefijo (no se
            # eleva al cuadrado/cubo el prefijo de LENGTHUNIT).
            scales[unit_type] = factor
            log.info(f"Unidad IFC detectada: {unit_type} prefijo={prefix!r} -> factor={factor}")
    except Exception as e:
        log.warning(f"Error leyendo unidades del IFC: {e}. Asumiendo SI base (m/m²/m³).")
    return scales


def _normalize_unit(
    prop_name: str,
    value: Any,
    length_scale: float = _CSV_FALLBACK_LENGTH_SCALE,
    area_scale: float | None = None,
    volume_scale: float | None = None,
) -> Any:
    """
    Convierte valores numéricos a m/m²/m³ según los factores de escala
    reales del modelo (uno por tipo de magnitud -- ver _get_unit_scales).

    Args:
        length_scale: factor de conversión longitud-origen -> metros.
        area_scale:   factor de conversión área-origen -> m². Si es None,
            usa length_scale**2 (fallback razonable solo cuando no se pudo
            leer AREAUNIT por separado, p.ej. en la ruta CSV).
        volume_scale: idem para volumen -> m³, fallback length_scale**3.
    """
    if area_scale is None:
        area_scale = length_scale ** 2
    if volume_scale is None:
        volume_scale = length_scale ** 3

    if not isinstance(value, (int, float)):
        return value
    key = prop_name.lower()
    if any(k in key for k in ("area", "superficie")):
        return round(value * area_scale, 6) if value > 1.0 else value
    if any(k in key for k in ("volume", "volumen")):
        return round(value * volume_scale, 9) if value > 1.0 else value
    if any(k in key for k in ("width", "height", "thickness", "grosor", "altura", "length", "largo")):
        return round(value * length_scale, 4) if value > 1.0 else value
    return value


def _is_revit_noise(name: str) -> bool:
    """Retorna True si la propiedad es ruido Revit no estándar IFC."""
    for prefix in config.REVIT_NOISE_PREFIXES:
        if name.startswith(prefix):
            return True
    return bool(re.match(r"^Revit_", name))


def _apply_alias(name: str) -> str:
    """Reemplaza aliases de propiedades por nombre canónico."""
    return config.PROPERTY_ALIASES.get(name, name)


def _clean_props(
    raw_props: dict,
    length_scale: float = _CSV_FALLBACK_LENGTH_SCALE,
    area_scale: float | None = None,
    volume_scale: float | None = None,
) -> dict:
    """
    Aplica los 4 criterios de limpieza sobre un diccionario de propiedades brutas.
    Retorna el diccionario limpio con nombres canónicos.

    Args:
        length_scale: factor de conversión longitud-origen -> metros (ver
            _normalize_unit). Para IFC debe venir de _get_unit_scales();
            para CSV se usa el fallback mm->m por defecto.
        area_scale, volume_scale: idem para área/volumen -- IFC permite
            declararlas independientes de LENGTHUNIT, no se derivan
            elevando length_scale al cuadrado/cubo cuando se conocen.
    """
    seen_canonical: dict[str, Any] = {}

    for raw_name, value in raw_props.items():
        # Criterio 1: NULL o vacío
        if value is None or value == "" or value == "None":
            continue

        # Criterio 2: Ruido Revit
        if _is_revit_noise(raw_name):
            continue

        # Nombre canónico (extrae parte después del último "_" si es Pset_*)
        short_name = raw_name.split("_")[-1] if "_" in raw_name else raw_name
        canonical = _apply_alias(short_name)

        # Criterio 3: Normalizar unidad
        value = _normalize_unit(
            canonical, value,
            length_scale=length_scale, area_scale=area_scale, volume_scale=volume_scale,
        )

        # Criterio 4: Deduplicar – prioriza la primera aparición (Psets estándar primero)
        if canonical not in seen_canonical:
            seen_canonical[canonical] = value

    return seen_canonical


# ---------------------------------------------------------------------------
# Extracción desde IFC (cuando ifcopenshell está disponible)
# ---------------------------------------------------------------------------

def _extract_psets(element) -> dict:
    """Extrae todos los PropertySets de un elemento IFC como dict plano."""
    props = {}
    try:
        psets = ifc_util.get_psets(element, psets_only=False)
        for pset_name, pset_props in psets.items():
            for prop_name, prop_value in pset_props.items():
                # ifcopenshell incluye el id STEP del Pset/Qto como clave "id":
                # es metadata interna, no una propiedad → se descarta.
                if prop_name == "id":
                    continue
                full_name = (
                    f"{pset_name}_{prop_name}"
                    if pset_name not in ("", "BaseQuantities")
                    else prop_name
                )
                props[full_name] = prop_value
    except Exception:
        pass
    return props


def _get_container_storey(element) -> str:
    """Obtiene el nombre del IfcBuildingStorey que contiene el elemento."""
    try:
        for rel in element.ContainedInStructure:
            container = rel.RelatingStructure
            if container.is_a("IfcBuildingStorey"):
                return container.Name or "Piso_Desconocido"
    except Exception:
        pass
    return "Piso_Desconocido"


def extract_from_ifc(ifc_path: str) -> list[dict]:
    """
    Parsea el archivo IFC y retorna una lista de objetos BIM limpios.
    Cada objeto es un dict: global_id, ifc_class, nombre, piso, propiedades.

    Raises:
        RuntimeError: si ifcopenshell no está instalado.
        FileNotFoundError: si el archivo no existe.
    """
    if not IFC_AVAILABLE:
        raise RuntimeError("ifcopenshell no está instalado. Ejecuta: pip install ifcopenshell")
    if not os.path.exists(ifc_path):
        raise FileNotFoundError(f"Archivo IFC no encontrado: {ifc_path}")

    log.info(f"Abriendo IFC: {ifc_path}")
    model = ifcopenshell.open(ifc_path)
    unit_scales = _get_unit_scales(model)

    objects = []
    for ifc_class in config.IFC_RELEVANT_CLASSES:
        elements = model.by_type(ifc_class)
        log.info(f"  {ifc_class}: {len(elements)} elementos")
        for el in elements:
            raw_props = _extract_psets(el)
            clean = _clean_props(
                raw_props,
                length_scale=unit_scales["LENGTHUNIT"],
                area_scale=unit_scales["AREAUNIT"],
                volume_scale=unit_scales["VOLUMEUNIT"],
            )
            obj = {
                "global_id":   el.GlobalId,
                "ifc_class":   ifc_class,
                "nombre":      getattr(el, "Name", None) or "",
                "piso":        _get_container_storey(el),
                "propiedades": clean,
            }
            objects.append(obj)

    log.info(f"Total objetos extraídos (IFC): {len(objects)}")
    return objects


# ---------------------------------------------------------------------------
# Extracción desde CSV (fallback)
# ---------------------------------------------------------------------------

_REVIT_CLASS_MAP = {
    "IfcWall":                  "IfcWall",
    "IfcSlab":                  "IfcSlab",
    "IfcColumn":                "IfcColumn",
    "IfcBeam":                  "IfcBeam",
    "IfcRoof":                  "IfcRoof",
    "IfcStair":                 "IfcStair",
    "IfcDoor":                  "IfcDoor",
    "IfcWindow":                "IfcWindow",
    "IfcSpace":                 "IfcSpace",
    "IfcBuildingStorey":        "IfcBuildingStorey",
    # Nombres en español que Revit exporta en la columna Category
    "Muros":                    "IfcWall",
    "Suelos":                   "IfcSlab",
    "Techos":                   "IfcRoof",
    "Pilares":                  "IfcColumn",
    "Vigas":                    "IfcBeam",
    "Escaleras":                "IfcStair",
    "Puertas":                  "IfcDoor",
    "Ventanas":                 "IfcWindow",
    "Espacios":                 "IfcSpace",
    "Plantas de edificio":      "IfcBuildingStorey",
}


def _normalize_ifc_class(raw: str) -> str:
    """Mapea el nombre de Category de Revit a clase IFC canónica."""
    return _REVIT_CLASS_MAP.get(raw, raw)


def _find_column(df: "pd.DataFrame", candidates: list[str]) -> str | None:
    """Devuelve el nombre de la primera columna del DataFrame que coincida con candidates."""
    for c in candidates:
        if c in df.columns:
            return c
    return None


def extract_from_csv(csv_path: str) -> list[dict]:
    """
    Procesa un CSV con datos IFC exportados.
    Asume columnas: GlobalId, IfcClass, Name, y columnas de propiedades adicionales.
    Filtra solo las clases IFC relevantes definidas en config.
    """
    if not os.path.exists(csv_path):
        raise FileNotFoundError(f"Archivo CSV no encontrado: {csv_path}")

    log.info(f"Leyendo CSV: {csv_path}")
    # El CSV exportado por Revit usa ; como separador y puede tener BOM UTF-8
    for sep in (";", ",", "\t"):
        try:
            df = pd.read_csv(csv_path, dtype=str, sep=sep, encoding="utf-8-sig", on_bad_lines="skip")
            if df.shape[1] > 1:
                break
        except Exception:
            continue
    df.columns = [c.strip() for c in df.columns]

    id_col    = _find_column(df, ["IfcGUID", "GlobalId", "global_id", "GUID"])
    class_col = _find_column(df, ["Category", "IfcClass", "ifc_class", "IFCClass", "Type"])
    name_col  = _find_column(df, ["Name", "nombre", "ElementName"])

    if id_col is None:
        raise ValueError("El CSV no contiene columna de GlobalId reconocible.")

    prop_cols = [c for c in df.columns if c not in filter(None, [id_col, class_col, name_col])]

    objects = []
    for _, row in df.iterrows():
        global_id = str(row[id_col]).strip()
        if not global_id or global_id == "nan":
            continue

        raw_class = str(row[class_col]).strip() if class_col else "Desconocido"
        ifc_class = _normalize_ifc_class(raw_class)

        if ifc_class not in config.IFC_RELEVANT_CLASSES:
            continue

        nombre = str(row[name_col]).strip() if name_col else ""

        raw_props = {}
        for col in prop_cols:
            val = row[col]
            if pd.notna(val) and str(val).strip() not in ("", "nan", "None"):
                raw_props[col] = str(val).strip()

        clean = _clean_props(raw_props)
        objects.append({
            "global_id":   global_id,
            "ifc_class":   ifc_class,
            "nombre":      nombre,
            "piso":        clean.pop("Storey", clean.pop("Level", "Piso_Desconocido")),
            "propiedades": clean,
        })

    log.info(f"Total objetos extraídos (CSV): {len(objects)}")
    return objects


# ---------------------------------------------------------------------------
# Merge IFC + CSV y serialización
# ---------------------------------------------------------------------------

def merge_and_save(ifc_objects: list[dict], csv_objects: list[dict], out_path: str) -> list[dict]:
    """
    Combina objetos IFC y CSV. El CSV complementa propiedades faltantes por GlobalId.
    Guarda el resultado en JSON.
    """
    csv_index = {o["global_id"]: o for o in csv_objects}
    merged = []

    for obj in ifc_objects:
        gid = obj["global_id"]
        if gid in csv_index:
            csv_props = csv_index[gid]["propiedades"]
            for k, v in csv_props.items():
                if k not in obj["propiedades"]:
                    obj["propiedades"][k] = v
        merged.append(obj)

    ifc_ids = {o["global_id"] for o in ifc_objects}
    for obj in csv_objects:
        if obj["global_id"] not in ifc_ids:
            merged.append(obj)

    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(merged, f, ensure_ascii=False, indent=2)

    log.info(f"Dataset limpio guardado: {out_path} ({len(merged)} objetos)")
    return merged


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def run(
    ifc_path: str = config.IFC_FILE,
    csv_path: str = config.CSV_FILE,
    out_path: str = config.BIM_CLEAN_JSON,
) -> list[dict]:
    """
    Ejecuta el pipeline completo de extracción y limpieza.

    Intenta IFC primero (si ifcopenshell está disponible), luego CSV.
    Si ninguno está disponible, devuelve lista vacía para que el pipeline
    principal use el dataset de demostración.

    Returns:
        Lista de objetos BIM limpios (puede ser vacía).
    """
    ifc_objects, csv_objects = [], []

    # Intentar extracción desde IFC
    if os.path.exists(ifc_path) and IFC_AVAILABLE:
        try:
            ifc_objects = extract_from_ifc(ifc_path)
        except Exception as e:
            log.error(f"Error extrayendo IFC: {e}")
    elif not IFC_AVAILABLE:
        log.warning("ifcopenshell no disponible. Se usará CSV si existe.")
    else:
        log.info(f"Archivo IFC no encontrado: {ifc_path}")

    # Intentar extracción desde CSV
    if os.path.exists(csv_path):
        try:
            csv_objects = extract_from_csv(csv_path)
        except Exception as e:
            log.error(f"Error extrayendo CSV: {e}")
    else:
        log.info(f"Archivo CSV no encontrado: {csv_path}")

    if not ifc_objects and not csv_objects:
        log.warning("No se encontraron datos de entrada. El pipeline usará dataset de demostración.")
        return []

    merged = merge_and_save(ifc_objects, csv_objects, out_path)
    log.info(f"ETL completado: {len(merged)} objetos BIM")
    return merged


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    result = run()
    print(f"\n{len(result)} objetos extraídos")
    for obj in result[:3]:
        print(f"  {obj['global_id']} | {obj['ifc_class']} | {obj['nombre']} | {obj['piso']}")
