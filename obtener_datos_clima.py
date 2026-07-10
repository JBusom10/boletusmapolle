"""
Descarga de features climáticas para BoletusMap.

Cambios clave frente a la versión anterior:
  1) DEDUP POR REJILLA: colapsa los ~60.000 puntos a sus celdas de rejilla
     (el clima no varía a escala sub-km), consulta solo las celdas únicas y
     luego UNE las features de vuelta a todos los puntos. Es lo que te mete
     por debajo del límite gratuito de Open-Meteo (10.000 de "peso"/día).
  2) BATCHING MULTI-COORDENADA: manda hasta N celdas por petición
     (Open-Meteo admite hasta 1.000), reduciendo peticiones HTTP y el riesgo
     de 429 / bloqueo de IP.
  3) HR MEDIA CORRECTA: 'relative_humidity_2m_mean' NO existe como variable
     diaria en Open-Meteo (por eso los bloques venían vacíos). Se calcula la
     media diaria a partir de la variable horaria.

Recuerda: el tramo gratuito es SOLO uso no comercial (CC BY 4.0, atribución).
"""

import argparse
import random
import time
from datetime import date

import pandas as pd
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

# ----------------------------- Parámetros ----------------------------------
ARCHIVO_MUESTRA   = "puntos_muestra_60000.csv"
RESOLUCION_GRID   = 0.02     # grados (~2 km). Súbelo (0.03 ≈ 3 km) si te pasas del límite.
LOCS_POR_PETICION = 200      # celdas por petición (máx. 1000 en Open-Meteo)
DIAS              = 15       # ventana hacia atrás
TIMEOUT           = 60
PAUSA_MIN, PAUSA_MAX = 1.0, 2.0

BASE_URL    = "https://api.open-meteo.com/v1/forecast"
DAILY_VARS  = ["precipitation_sum", "temperature_2m_max", "temperature_2m_min"]
HOURLY_VARS = ["relative_humidity_2m"]   # la media diaria se calcula a mano


# ----------------------------- Utilidades ----------------------------------
def crear_sesion():
    sesion = requests.Session()
    retry = Retry(
        total=5,
        backoff_factor=3,                       # 3, 6, 12, 24... s entre reintentos
        status_forcelist=[429, 500, 502, 503, 504],
        allowed_methods=["GET"],
        respect_retry_after_header=True,        # respeta el Retry-After del 429
    )
    sesion.mount("https://", HTTPAdapter(max_retries=retry))
    sesion.headers.update({"User-Agent": "boletusmap/1.0 (uso no comercial)"})
    return sesion


def pedir_lote(sesion, celdas, fecha_inicio, fecha_hoy):
    """Una petición con muchas celdas. Devuelve lista de respuestas (una por celda)."""
    lats = ",".join(f"{v:.4f}" for v in celdas["cell_lat"])
    lons = ",".join(f"{v:.4f}" for v in celdas["cell_lon"])
    params = {
        "latitude": lats,
        "longitude": lons,
        "daily": ",".join(DAILY_VARS),
        "hourly": ",".join(HOURLY_VARS),
        "timezone": "auto",
        "start_date": fecha_inicio,
        "end_date": fecha_hoy,
    }
    r = sesion.get(BASE_URL, params=params, timeout=TIMEOUT)
    r.raise_for_status()
    js = r.json()
    return js if isinstance(js, list) else [js]   # 1 celda -> dict; varias -> list


def features_de_respuesta(resp):
    """Extrae las features de una respuesta de una celda. None si no hay datos."""
    d = resp.get("daily") or {}
    if not d or "precipitation_sum" not in d:
        return None

    precip = [x for x in d.get("precipitation_sum", []) if x is not None]
    tmax   = [x for x in d.get("temperature_2m_max", []) if x is not None]
    tmin   = [x for x in d.get("temperature_2m_min", []) if x is not None]

    def media_ult(v, n):
        v = v[-n:]
        return round(sum(v) / len(v), 2) if v else None

    # HR: media diaria a partir de la horaria, luego media de los últimos 7 días
    h = resp.get("hourly") or {}
    hr, tiempos = h.get("relative_humidity_2m"), h.get("time")
    hr_media_7d = None
    if hr and tiempos:
        serie = pd.Series(hr, index=pd.to_datetime(tiempos)).dropna()
        diaria = serie.resample("D").mean()
        if len(diaria):
            hr_media_7d = round(float(diaria.tail(7).mean()), 2)

    return {
        "precipitacion_7d":  round(sum(precip[-7:]), 2)  if precip else None,
        "precipitacion_15d": round(sum(precip[-15:]), 2) if precip else None,
        "temp_max_media":    media_ult(tmax, 7),
        "temp_min_media":    media_ult(tmin, 7),
        "humedad_media":     hr_media_7d,
    }


def asignar_celdas(df, res):
    """Añade cell_lat, cell_lon, cell_id redondeando a la rejilla."""
    df = df.copy()
    df["cell_lat"] = (df["lat"] / res).round() * res
    df["cell_lon"] = (df["lon"] / res).round() * res
    df["cell_id"] = (df["cell_lat"].round(4).astype(str) + "_" +
                     df["cell_lon"].round(4).astype(str))
    return df


# ------------------------------- Main --------------------------------------
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bloque", type=int, default=None,
                    help="Opcional (compatibilidad). Si se omite, procesa TODOS los puntos.")
    ap.add_argument("--resolucion", type=float, default=RESOLUCION_GRID)
    ap.add_argument("--locs-por-peticion", type=int, default=LOCS_POR_PETICION)
    args = ap.parse_args()

    fecha_hoy = date.today().isoformat()
    fecha_inicio = (pd.to_datetime(fecha_hoy) - pd.Timedelta(days=DIAS)).date().isoformat()

    df = pd.read_csv(ARCHIVO_MUESTRA)

    # Compatibilidad con el pipeline por bloques (recomendado: no usar --bloque)
    if args.bloque is not None:
        ini, fin = (args.bloque - 1) * 10000, args.bloque * 10000
        df = df.iloc[ini:fin].copy()
        sufijo = f"_bloque_{args.bloque}"
    else:
        sufijo = ""

    # 1) Dedup por rejilla
    df = asignar_celdas(df, args.resolucion)
    celdas = (df.groupby("cell_id", as_index=False)
                .agg(cell_lat=("cell_lat", "first"), cell_lon=("cell_lon", "first")))
    n = len(celdas)
    nvars = len(DAILY_VARS) + len(HOURLY_VARS)
    peso = round(n * (DIAS / 14) * max(1.0, nvars / 10), 1)
    print(f"{len(df):,} puntos -> {n:,} celdas únicas (rejilla {args.resolucion}°)")
    print(f"Peso estimado Open-Meteo: ~{peso:,} / 10.000 diarias "
          f"({n} ubic. x {DIAS}/14 dias x {nvars}/10 vars)")
    if peso > 10000:
        print("⚠ Por encima del límite: sube --resolucion (rejilla más gruesa).")

    # 2) Petición por lotes de celdas
    sesion = crear_sesion()
    feats = {}
    lote = args.locs_por_peticion
    for i in range(0, n, lote):
        sub = celdas.iloc[i:i + lote]
        try:
            respuestas = pedir_lote(sesion, sub, fecha_inicio, fecha_hoy)
            if len(respuestas) != len(sub):
                print(f"  lote {i//lote+1}: aviso, "
                      f"{len(respuestas)} respuestas para {len(sub)} celdas")
            for cell_id, resp in zip(sub["cell_id"], respuestas):
                f = features_de_respuesta(resp)
                if f:
                    feats[cell_id] = f
            print(f"  lote {i//lote+1}: {len(sub)} celdas OK")
        except Exception as e:
            print(f"  lote {i//lote+1}: ERROR {e}")
        time.sleep(random.uniform(PAUSA_MIN, PAUSA_MAX))

    # 3) Une las features de cada celda de vuelta a TODOS los puntos
    feat_df = pd.DataFrame.from_dict(feats, orient="index")
    feat_df.index.name = "cell_id"
    salida = df.merge(feat_df, on="cell_id", how="left")
    salida["fecha_cache"] = fecha_hoy
    salida = salida.drop(columns=["cell_lat", "cell_lon", "cell_id"])

    sin_datos = int(salida["precipitacion_7d"].isna().sum())
    if sin_datos:
        print(f"⚠ {sin_datos:,} puntos sin datos (celda fallida).")

    archivo = f"cache_clima{sufijo}.csv"
    salida.to_csv(archivo, index=False)
    salida.to_csv("cache_clima.csv", index=False)   # copia estable para el pipeline
    print(f"✅ {len(salida):,} filas -> {archivo}")


if __name__ == "__main__":
    main()
