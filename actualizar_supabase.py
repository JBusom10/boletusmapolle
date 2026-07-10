"""
Sube cache_clima.csv a la tabla `puntos_prediccion` de Supabase con upsert.

Correcciones frente a la versión anterior:
  1) NaN -> None: los puntos sin datos traían NaN (no es JSON válido y rompía
     la subida o insertaba el literal 'NaN'). Se convierten a None (NULL en BD).
  2) on_conflict como STRING ("lat,lon"), no como lista: supabase-py espera texto.
  3) Subida POR LOTES (evita payloads de 60.000 filas de golpe -> timeouts).
  4) Falla de verdad (sys.exit(1)) si algún lote da error, para que el workflow
     de GitHub Actions se ponga en rojo en vez de en verde silencioso.

REQUISITO EN BD: la tabla debe tener un índice/constraint UNIQUE sobre las mismas
columnas de CLAVE_CONFLICTO, si no, Postgres devuelve el error 42P10
("no unique or exclusion constraint matching the ON CONFLICT specification").
  -> Recomendado: UNIQUE sobre (utm_x, utm_y) (enteros, estables) en vez de floats.
     Si usas esa clave, pon CLAVE_CONFLICTO = "utm_x,utm_y".
"""

import os
import sys

import numpy as np
import pandas as pd
from supabase import create_client, Client

# ------------------------------ Parámetros ---------------------------------
TABLA            = "puntos_prediccion"
CLAVE_CONFLICTO  = "lat,lon"     # columnas con UNIQUE en la BD. Mejor: "utm_x,utm_y"
TAM_LOTE         = 1000          # filas por petición
# Columnas que se suben (deben existir en la tabla). Estas coinciden con tu
# fichero puntos_climaticos_completo_*.csv. Nota: se omite 'corine_equivalente'
# porque tu tabla no lo tiene. Ajusta la lista si tu esquema difiere.
COLUMNAS         = [
    "lat", "lon", "altitud", "vegetacion",
    "precipitacion_7d", "precipitacion_15d",
    "temp_max_media", "temp_min_media", "humedad_media",
    "fecha_cache", "utm_x", "utm_y",
]
# ---------------------------------------------------------------------------

archivo_csv = sys.argv[1] if len(sys.argv) > 1 else "cache_clima.csv"

url = os.environ["SUPABASE_URL"]
key = os.environ["SUPABASE_KEY"]
supabase: Client = create_client(url, key)

# Cargar y limpiar
df = pd.read_csv(archivo_csv)
if COLUMNAS:
    df = df[COLUMNAS]

# NaN/NaT -> None para que sea JSON válido (NULL en la base de datos)
df = df.replace({np.nan: None})
registros = df.to_dict(orient="records")

total = len(registros)
print(f"Subiendo {total:,} filas a '{TABLA}' (lotes de {TAM_LOTE}, "
      f"on_conflict={CLAVE_CONFLICTO})")

errores = 0
for i in range(0, total, TAM_LOTE):
    lote = registros[i:i + TAM_LOTE]
    try:
        supabase.table(TABLA).upsert(
            lote,
            on_conflict=CLAVE_CONFLICTO,
        ).execute()
        print(f"  lote {i//TAM_LOTE + 1}: {len(lote)} filas OK")
    except Exception as e:
        errores += 1
        print(f"  lote {i//TAM_LOTE + 1}: ERROR {e}")

if errores:
    print(f"❌ {errores} lote(s) fallaron.")
    sys.exit(1)

print(f"✅ {total:,} filas subidas correctamente con upsert.")
