// ============================================================
// Schema Neo4j – Smart Auto-Linker (BIM-Normativa-IoT Graph)
// ============================================================
// Ejecutar una vez al inicializar la base de datos.
// Uso: python src/pipeline.py --migrate
//
// Nodos:
//   BimObject         – elemento constructivo extraído del IFC/CSV
//   NormativaArticulo – artículo de Decreto 49 / OGUC
//   Sensor            – sensor IoT (Acembee electricidad / CleverTrack)
//
// Relaciones:
//   CUMPLE_CON              – score >= 0.75  (cumplimiento confirmado)
//   REQUIERE_VERIFICACION   – score >= 0.45  (requiere revisión técnica)
//   MONITOREA               – Sensor → BimObject (match forzado zona/tipo)
// ============================================================

// ------------------------------------------------------------
// 1. Constraints de unicidad (también crean índice implícito)
// ------------------------------------------------------------

// Cada objeto BIM se identifica por su GlobalId IFC
CREATE CONSTRAINT bim_global_id IF NOT EXISTS
  FOR (b:BimObject) REQUIRE b.global_id IS UNIQUE;

// Cada artículo normativo se identifica por su ID canónico
CREATE CONSTRAINT normativa_id_articulo IF NOT EXISTS
  FOR (n:NormativaArticulo) REQUIRE n.id_articulo IS UNIQUE;

// Cada sensor IoT se identifica por sensor_id (tipo_idoriginal)
CREATE CONSTRAINT sensor_id IF NOT EXISTS
  FOR (s:Sensor) REQUIRE s.sensor_id IS UNIQUE;

// ------------------------------------------------------------
// 2. Índices adicionales para consultas frecuentes
// ------------------------------------------------------------

// Búsquedas por clase IFC (ej: todos los IfcWall)
CREATE INDEX bim_ifc_class IF NOT EXISTS
  FOR (b:BimObject) ON (b.ifc_class);

// Búsquedas por piso/planta
CREATE INDEX bim_piso IF NOT EXISTS
  FOR (b:BimObject) ON (b.piso);

// Búsquedas de normativa por fuente (Decreto_49, OGUC, etc.)
CREATE INDEX normativa_fuente IF NOT EXISTS
  FOR (n:NormativaArticulo) ON (n.fuente);

// Búsquedas de normativa por tipo de elemento que regula
CREATE INDEX normativa_tipo_elemento IF NOT EXISTS
  FOR (n:NormativaArticulo) ON (n.tipo_elemento);

// Búsquedas de sensores por tipo (electricity, fuel, telemetry)
CREATE INDEX sensor_tipo IF NOT EXISTS
  FOR (s:Sensor) ON (s.tipo);

// ------------------------------------------------------------
// 3. Verificación del schema
// ------------------------------------------------------------
// Ejecutar para confirmar que los constraints e índices existen:
//   SHOW CONSTRAINTS;
//   SHOW INDEXES;

// ------------------------------------------------------------
// 4. Ejemplo de inserción de nodos (referencia)
// ------------------------------------------------------------

// -- Nodo BimObject --
// MERGE (b:BimObject {global_id: "1xS3BCk291UvhgP2dvNsgp"})
// SET b.ifc_class = "IfcWall",
//     b.nombre    = "Muro exterior norte",
//     b.piso      = "Piso 1",
//     b.material  = "hormigon armado",
//     b.grosor    = 0.20,
//     b.altura    = 2.50;

// -- Nodo NormativaArticulo --
// MERGE (n:NormativaArticulo {id_articulo: "D49-Art5.1"})
// SET n.fuente             = "Decreto_49",
//     n.tipo_elemento      = "IfcWall",
//     n.parametro_regulado = "grosor_minimo",
//     n.texto              = "Los muros de carga de hormigón armado...",
//     n.pagina             = 12,
//     n.capitulo           = "Título II - Condiciones de Seguridad Estructural";

// -- Relación CUMPLE_CON --
// MATCH (b:BimObject {global_id: "1xS3BCk291UvhgP2dvNsgp"})
// MATCH (n:NormativaArticulo {id_articulo: "D49-Art5.1"})
// MERGE (b)-[r:CUMPLE_CON]->(n)
// SET r.score     = 0.87,
//     r.timestamp = datetime();

// -- Relación REQUIERE_VERIFICACION --
// MATCH (b:BimObject {global_id: "1xS3BCk291UvhgP2dvNsgp"})
// MATCH (n:NormativaArticulo {id_articulo: "D49-Art5.3"})
// MERGE (b)-[r:REQUIERE_VERIFICACION]->(n)
// SET r.score     = 0.52,
//     r.timestamp = datetime();

// ------------------------------------------------------------
// 5. Consultas útiles de referencia
// ------------------------------------------------------------

// Obtener normativa vinculada a un objeto BIM específico:
// MATCH (b:BimObject {global_id: $gid})-[r]->(n:NormativaArticulo)
// RETURN b.nombre, type(r) AS relacion, r.score, n.id_articulo, n.texto
// ORDER BY r.score DESC;

// Estadísticas del grafo:
// MATCH (b:BimObject) WITH count(b) AS nbim
// MATCH (n:NormativaArticulo) WITH nbim, count(n) AS nnorm
// MATCH ()-[r:CUMPLE_CON]->() WITH nbim, nnorm, count(r) AS ncumple
// MATCH ()-[r:REQUIERE_VERIFICACION]->() RETURN nbim, nnorm, ncumple, count(r) AS nrequiere;
