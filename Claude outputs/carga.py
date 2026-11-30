"""EnVivo · fase 4 · construcción del grafo.

Hay que implementar la carga del grafo a partir de los ficheros NDJSON de
`datos/`, con el modelo que hayáis diseñado. Las firmas **no deben cambiarse**:
son el contrato de corrección.

**Requisito central: la carga debe ser idempotente.** Ejecutarla dos veces tiene
que dejar el grafo igual que ejecutarla una, de modo que un script que falle a
mitad se pueda relanzar sin duplicar nada.
"""

import json
from pathlib import Path

from neo4j import Driver

COLECCIONES = ["recinto", "artista", "evento", "asistente", "asistencia"]

# Una restricción de unicidad por etiqueta: (etiqueta, clave).
CLAVES = [
    ("Recinto", "nombre"),
    ("Artista", "nombre"),
    ("Evento", "id_evento"),
    ("Asistente", "email"),
    ("Genero", "nombre"),
    ("Ciudad", "nombre"),
    ("Zona", "nombre"),
]

# Cada sentencia recibe en $filas todos los documentos de un fichero.
# MERGE busca por la clave y solo crea si no existe; SET pone el resto.
CARGAS = {
    "recinto": [
        """
        UNWIND $filas AS f
        MERGE (r:Recinto {nombre: f.nombre})
        SET r.direccion = f.direccion,
            r.ubicacion = point({longitude: f.direccion_loc.coordinates[0],
                                 latitude: f.direccion_loc.coordinates[1]}),
            r.servicios = f.servicios
        MERGE (c:Ciudad {nombre: f.ciudad})
        MERGE (r)-[:UBICADO_EN]->(c)
        """,
        """
        UNWIND $filas AS f
        MATCH (r:Recinto {nombre: f.nombre})
        UNWIND f.zonas AS zona
        MERGE (z:Zona {nombre: zona.nombre})
        MERGE (r)-[t:TIENE_ZONA]->(z)
        SET t.asientos = zona.asientos
        """,
    ],
    "artista": [
        """
        UNWIND $filas AS f
        MERGE (a:Artista {nombre: f.nombre})
        SET a.pais = f.pais,
            a.anio_inicio = f.anio_inicio
        WITH a, f
        UNWIND f.generos AS genero
        MERGE (g:Genero {nombre: genero})
        MERGE (a)-[:DE_GENERO]->(g)
        """,
    ],
    "evento": [
        """
        UNWIND $filas AS f
        MERGE (e:Evento {id_evento: f.id_evento})
        SET e.titulo = f.titulo,
            e.fecha = datetime(f.fecha["$date"]),
            e.estado = f.estado
        WITH e, f
        MATCH (r:Recinto {nombre: f.recinto})
        MERGE (e)-[:CELEBRADO_EN]->(r)
        """,
        """
        UNWIND $filas AS f
        MATCH (e:Evento {id_evento: f.id_evento})
        UNWIND f.artistas AS artista
        MATCH (a:Artista {nombre: artista})
        MERGE (a)-[:ACTUO_EN]->(e)
        """,
        """
        UNWIND $filas AS f
        MATCH (e:Evento {id_evento: f.id_evento})
        UNWIND f.precios_por_zona AS p
        MERGE (z:Zona {nombre: p.zona})
        MERGE (e)-[v:VENDE_ZONA]->(z)
        SET v.precio = p.precio,
            v.vendidas = p.vendidas
        """,
    ],
    "asistente": [
        # La dirección es siempre "Ciudad, País".
        """
        UNWIND $filas AS f
        MERGE (p:Asistente {email: f.email})
        SET p.nombre = f.nombre,
            p.fecha_alta = datetime(f.fecha_alta["$date"])
        WITH p, f, split(f.direccion, ",") AS partes
        MERGE (c:Ciudad {nombre: trim(partes[0])})
        SET c.pais = trim(partes[1]),
            c.ubicacion = point({longitude: f.direccion_loc.coordinates[0],
                                 latitude: f.direccion_loc.coordinates[1]})
        MERGE (p)-[:VIVE_EN]->(c)
        """,
        """
        UNWIND $filas AS f
        MATCH (p:Asistente {email: f.email})
        UNWIND f.preferencias AS genero
        MERGE (g:Genero {nombre: genero})
        MERGE (p)-[:PREFIERE]->(g)
        """,
    ],
    "asistencia": [
        """
        UNWIND $filas AS f
        MATCH (p:Asistente {email: f.email})
        MATCH (e:Evento {id_evento: f.id_evento})
        MERGE (p)-[a:ASISTIO_A]->(e)
        SET a.valoracion = f.valoracion
        """,
    ],
}


def lee_ndjson(directorio: Path, nombre: str) -> list[dict]:
    """Lee un fichero NDJSON: un documento JSON por línea."""
    ruta = Path(directorio) / f"{nombre}.json"
    return [
        json.loads(linea)
        for linea in ruta.read_text(encoding="utf-8").splitlines()
        if linea.strip()
    ]


def crea_restricciones(driver: Driver) -> None:
    """Crea las restricciones de unicidad del modelo.

    Todo nodo del grafo tiene que tener una etiqueta con restricción de
    unicidad sobre su clave.
    """
    with driver.session() as sesion:
        for etiqueta, clave in CLAVES:
            # Las etiquetas no admiten parámetros; salen de la constante CLAVES.
            sesion.run(
                f"CREATE CONSTRAINT {etiqueta.lower()}_{clave} IF NOT EXISTS "
                f"FOR (n:{etiqueta}) REQUIRE n.{clave} IS UNIQUE"
            ).consume()


def carga_grafo(driver: Driver, directorio: str | Path = "datos") -> dict[str, int]:
    """Construye el grafo completo y devuelve cuántas filas ha procesado.

    El valor de retorno es un diccionario `{"recinto": 6, "artista": 12, ...}`
    con una entrada por colección.

    Las fechas vienen en Extended JSON (`{"$date": "..."}`) y se almacenan
    como tipo temporal, no como texto.
    """
    crea_restricciones(driver)
    resumen = {}
    with driver.session() as sesion:
        # El orden de COLECCIONES garantiza que lo referenciado ya existe.
        for coleccion in COLECCIONES:
            filas = lee_ndjson(directorio, coleccion)
            for sentencia in CARGAS[coleccion]:
                sesion.run(sentencia, filas=filas).consume()
            resumen[coleccion] = len(filas)
    return resumen


def vacia_grafo(driver: Driver) -> None:
    """Borra todos los nodos y relaciones del grafo."""
    with driver.session() as sesion:
        sesion.run("MATCH (n) DETACH DELETE n").consume()
