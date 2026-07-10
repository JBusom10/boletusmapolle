# BoletusMap — pipeline diario de clima

Descarga diaria de variables climáticas para estimar producción de setas y las
sube a Supabase. Corre solo con **GitHub Actions** (un único workflow).

## Cómo funciona

1. `obtener_datos_clima.py`
   - Colapsa los ~60.000 puntos a **celdas de rejilla** (~2 km): el clima no varía
     a escala sub-km, así que consultar 60.000 puntos es sobremuestrear.
     Con la rejilla por defecto (0.02°) quedan ~4.200 celdas únicas.
   - Pide el clima a **Open-Meteo por lotes** (batching multi-coordenada).
     Peso estimado ~4.500 / 10.000 llamadas diarias del tramo gratuito.
   - **Une** las features de cada celda de vuelta a los 60.000 puntos.
   - Escribe `cache_clima.csv`.
2. `actualizar_supabase.py`
   - Sube `cache_clima.csv` a la tabla `puntos_prediccion` con **upsert por lotes**.

Ambos los dispara `.github/workflows/pipeline_diario.yml` cada día a las 01:00 UTC
(o a mano con *Run workflow*).

## Estructura

```
boletusmap/
├── .github/workflows/
│   └── pipeline_diario.yml      # único workflow (descarga → subida)
├── obtener_datos_clima.py       # dedup por rejilla + batching Open-Meteo
├── actualizar_supabase.py       # upsert por lotes a Supabase
├── requirements.txt
├── puntos_muestra_60000.csv     # entrada (60.000 puntos; debe estar en el repo)
└── .gitignore
```

## Qué tienes que adaptar (checklist)

1. **Secrets del repo** — *Settings → Secrets and variables → Actions*:
   - `SUPABASE_URL`
   - `SUPABASE_KEY`  (usa la *service_role* si vas a escribir con upsert)

2. **Índice UNIQUE en la tabla** (imprescindible para el `on_conflict` del upsert;
   si falta, Postgres da error `42P10`):
   ```sql
   create unique index if not exists ux_puntos_latlon
     on puntos_prediccion (lat, lon);
   ```
   Recomendado usar mejor `(utm_x, utm_y)` (enteros, estables) y poner en
   `actualizar_supabase.py`: `CLAVE_CONFLICTO = "utm_x,utm_y"`.

3. **Columnas de la tabla** — `actualizar_supabase.py` sube estas 12 (las de tu
   `puntos_climaticos_completo_*.csv`):
   `lat, lon, altitud, vegetacion, precipitacion_7d, precipitacion_15d,
   temp_max_media, temp_min_media, humedad_media, fecha_cache, utm_x, utm_y`.
   Si tu esquema difiere, edita la lista `COLUMNAS`.

4. **Permisos de Actions** — *Settings → Actions → General → Workflow permissions*:
   deja **Read repository contents** (el pipeline no escribe en el repo). Si algún
   día vuelves a commitear datos, ahí se cambia a *Read and write*.

5. **Resolución de rejilla** — por defecto `RESOLUCION_GRID = 0.02` (~2 km,
   ~4.200 celdas). El script imprime el peso estimado; si superas 10.000, sube el
   valor (rejilla más gruesa). Referencia con los 60.000 puntos actuales:
   `0.015°`→7.166 celdas · `0.02°`→4.212 · `0.03°`→1.967 · `0.05°`→774.

6. **Uso comercial** — el tramo gratuito de Open-Meteo es **solo no comercial**
   (CC BY 4.0, atribución obligatoria). Si es para un cliente de pago, usa el plan
   comercial (`customer-api.open-meteo.com` con key) o autohospeda el servidor
   open-source de Open-Meteo (sin límites de tasa).

## Borra los workflows y scripts antiguos

Este pipeline sustituye a la estructura por bloques. Elimina del repo:

- `.github/workflows/planificador_diario.yml`
- `.github/workflows/bloque_1.yml` … `bloque_6.yml`
- `.github/workflows/subir_bloque_1.yml` … `subir_bloque_6.yml`
- `.github/workflows/subir_bloque_1_manual.yml`
- `.github/workflows/unir_bloques.yml`
- `.github/workflows/obtener_datos_clima_bloque_1.py`
- `unir_bloques.py`
- `subir_a_supabase.py`  (lo reemplaza `actualizar_supabase.py`)

Si no los borras, se ejecutarán a la vez y duplicarán trabajo (y fallarán, que es
justo lo que veníamos arreglando).

## Probar

*Actions → 🍄 Pipeline diario → Run workflow*. En el log deberías ver
`~22 lotes OK`, el peso `~4.513 / 10.000` y las filas subidas a Supabase.
