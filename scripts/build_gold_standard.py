"""
Construcción del Gold Standard -- Smart Auto-Linker
=====================================================
Genera data/processed/gold_standard.json: pares (BimObject, NormativaArticulo)
etiquetados manualmente como relevantes, para evaluar Context Precision,
Recall@K y MRR (Tarea 1.3 / 2.4 de la Metodología, Capítulo 5 de la tesis).

Metodología de construcción (documentada en el Capítulo 10):
  1. Se descartaron los artículos clasificados automáticamente por
     tipo_elemento/parametro_regulado (normativa_processor.py) sin
     verificación manual: sobre una muestra de esas etiquetas se detectó
     una tasa alta de falsos positivos (el clasificador por palabras clave
     matchea texto administrativo/urbanístico que menciona incidentalmente
     "muro" o "área" sin ser una exigencia técnica real).
  2. Se seleccionaron manualmente artículos del Título 4 ("De las
     Edificaciones") y Título 5 ("De las Disposiciones Especiales sobre
     Construcción") de la OGUC, verificando el texto completo de cada uno
     para confirmar que efectivamente regula el elemento constructivo en
     cuestión, con foco en artículos con un requisito numérico explícito.
  3. Se emparejó cada artículo verificado con una muestra representativa y
     diversa de objetos BIM reales de esa clase IFC (data/processed/bim_clean.json),
     evitando repetir exactamente la misma propiedad dos veces cuando había
     variedad disponible en el corpus.

Todos los pares están etiquetados relevante=True (verdaderos positivos para
el cálculo de Recall@K y MRR); el conjunto de "no relevantes" para calcular
Precision se define implícitamente como cualquier artículo fuera del
gold standard que el sistema recupere para un objeto dado.
"""
import json
import os

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BIM_CLEAN_JSON = os.path.join(BASE_DIR, "data", "processed", "bim_clean.json")
GOLD_STANDARD_JSON = os.path.join(BASE_DIR, "data", "processed", "gold_standard.json")

# ---------------------------------------------------------------------------
# Artículos OGUC verificados manualmente (texto completo leído y confirmado
# como técnicamente relevante para la clase IFC indicada). El campo "nota"
# resume por qué se consideró relevante -- no es el texto legal completo.
# ---------------------------------------------------------------------------
ARTICULOS_VERIFICADOS = {
    "IfcWall": [
        ("OGUC-Art4.3.17.", "Revestimiento de 0,50 m delante de aberturas de chimenea cuando el muro tiene resistencia al fuego menor a F-60."),
        ("OGUC-Art4.3.3.", "Clasifica los edificios según tipo de protección contra el fuego exigida a sus elementos constructivos, incluidos los muros."),
        ("OGUC-Art5.6.2.", "Los muros de albañilería de ladrillo se construyen entre pilares y cadenas de hormigón armado; fija espesores mínimos."),
        ("OGUC-Art5.6.4.", "El ancho del pilar entre muros no puede ser menor que el espesor del propio muro (mínimo 0,15 m)."),
        ("OGUC-Art5.6.11.", "Los diafragmas/tabiques (entramados verticales) deben tener un espaciamiento máximo de 0,50 m entre pies derechos."),
        ("OGUC-Art5.1.7.", "Toda edificación debe ejecutarse conforme a un proyecto de cálculo estructural suscrito por un ingeniero."),
    ],
    "IfcWindow": [
        ("OGUC-Art4.1.2.", "Los locales habitables deben tener al menos una ventana con distancia mínima libre horizontal de 1,5 m para dormitorios."),
        ("OGUC-Art4.14.10.", "Las ventanas de locales de trabajo deben permitir una renovación mínima de aire cuando no hay medios mecánicos."),
    ],
    "IfcDoor": [
        ("OGUC-Art4.2.23.", "El ancho mínimo de las puertas debe cumplir lo establecido en el Art. 4.2.5 sumando los anchos individuales de las hojas."),
        ("OGUC-Art5.1.7.", "Toda edificación debe ejecutarse conforme a un proyecto de cálculo estructural suscrito por un ingeniero."),
    ],
    "IfcColumn": [
        ("OGUC-Art5.6.3.", "Los pilares de hormigón armado se colocan en las intersecciones de muros; exige pilar si la distancia excede 1,8x la altura del piso o 6 m."),
        ("OGUC-Art5.6.4.", "El ancho del pilar entre muros no puede ser menor que el espesor del propio muro (mínimo 0,15 m)."),
        ("OGUC-Art5.1.7.", "Toda edificación debe ejecutarse conforme a un proyecto de cálculo estructural suscrito por un ingeniero."),
    ],
    "IfcSlab": [
        ("OGUC-Art5.4.2.", "Fija las sobrecargas mínimas de cálculo para techos horizontales o de baja inclinación."),
        ("OGUC-Art5.6.9.", "Los entramados (que incluyen losas de piso tipo entramado de madera) deben cumplir condiciones de peso propio."),
        ("OGUC-Art5.1.7.", "Toda edificación debe ejecutarse conforme a un proyecto de cálculo estructural suscrito por un ingeniero."),
    ],
    "IfcRoof": [
        ("OGUC-Art5.4.2.", "Fija las sobrecargas mínimas de cálculo para techos horizontales o de baja inclinación."),
        ("OGUC-Art4.1.16.", "En edificios de 3+ pisos con línea de edificación coincidente con la línea oficial, regula la evacuación de aguas lluvias de la cubierta."),
    ],
}

# Cuántos objetos BIM distintos de cada clase se incluyen en el gold standard
# (muestra representativa, no el corpus completo -- ver justificación en el
# Capítulo 10 sobre por qué no se usan los 95 objetos).
MUESTRA_POR_CLASE = {
    "IfcWall": 10,
    "IfcWindow": 5,
    "IfcDoor": 3,
    "IfcColumn": 4,   # son todos los que existen en el corpus
    "IfcSlab": 5,
    "IfcRoof": 4,     # son todos los que existen en el corpus
}


def _muestra_diversa(objetos: list[dict], n: int) -> list[dict]:
    """
    Selecciona n objetos intentando maximizar diversidad de propiedades
    (grosor, altura, area) para no repetir exactamente el mismo dato dos
    veces cuando hay variedad disponible.
    """
    vistos = set()
    seleccion = []
    for o in objetos:
        p = o["propiedades"]
        clave = (p.get("grosor"), p.get("altura"), p.get("area"))
        if clave not in vistos:
            vistos.add(clave)
            seleccion.append(o)
        if len(seleccion) >= n:
            break
    # Si no hay suficiente diversidad, completa con lo que quede disponible
    if len(seleccion) < n:
        for o in objetos:
            if o not in seleccion:
                seleccion.append(o)
            if len(seleccion) >= n:
                break
    return seleccion[:n]


def build() -> list[dict]:
    with open(BIM_CLEAN_JSON, encoding="utf-8") as f:
        bim_objects = json.load(f)

    por_clase: dict[str, list[dict]] = {}
    for o in bim_objects:
        por_clase.setdefault(o["ifc_class"], []).append(o)

    pares = []
    for ifc_class, articulos in ARTICULOS_VERIFICADOS.items():
        objetos_clase = por_clase.get(ifc_class, [])
        n = MUESTRA_POR_CLASE.get(ifc_class, 5)
        muestra = _muestra_diversa(objetos_clase, n)

        for obj in muestra:
            for id_articulo, nota in articulos:
                pares.append({
                    "global_id": obj["global_id"],
                    "ifc_class": ifc_class,
                    "nombre_bim": obj["nombre"],
                    "propiedades_bim": {
                        k: v for k, v in obj["propiedades"].items()
                        if k in ("grosor", "altura", "area", "es_exterior", "carga_estructural")
                    },
                    "id_articulo": id_articulo,
                    "fuente": "OGUC",
                    "relevante": True,
                    "nota": nota,
                })

    return pares


def main() -> None:
    pares = build()
    os.makedirs(os.path.dirname(GOLD_STANDARD_JSON), exist_ok=True)
    with open(GOLD_STANDARD_JSON, "w", encoding="utf-8") as f:
        json.dump(pares, f, ensure_ascii=False, indent=2)

    print(f"Gold standard construido: {len(pares)} pares")
    from collections import Counter
    por_clase = Counter(p["ifc_class"] for p in pares)
    for k, v in por_clase.items():
        print(f"  {k}: {v} pares")
    articulos_unicos = len(set(p["id_articulo"] for p in pares))
    objetos_unicos = len(set(p["global_id"] for p in pares))
    print(f"  Objetos BIM distintos: {objetos_unicos}")
    print(f"  Artículos distintos: {articulos_unicos}")
    print(f"Guardado en: {GOLD_STANDARD_JSON}")


if __name__ == "__main__":
    main()
