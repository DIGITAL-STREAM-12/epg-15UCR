from datetime import datetime, timedelta, timezone
import json
import re
import sys
import xml.etree.ElementTree as ET
import requests

URL_PROGRAMACION = "https://quince.ucr.ac.cr/nuestra-programacion/"
URL_REST_SEMANA_FALLBACK = "https://quince.ucr.ac.cr/wp-json/quince/v1/semana"
TZ_CR = timezone(timedelta(hours=-6))
CHANNEL_ID = "quinceucr.cr"
CHANNEL_NAME = "Quince UCR"
ARCHIVO_SALIDA = "epg_quinceucr.xml"
DIAS_A_RECOPILAR = 3


def obtener_programas_crudos(session: requests.Session, fechas_objetivo: set[str]) -> list[dict]:
    """Obtiene los programas desde el JSON estático de QuinceEPGStatic o la API REST."""
    rest_base = URL_REST_SEMANA_FALLBACK

    try:
        resp_html = session.get(URL_PROGRAMACION, timeout=20)
        resp_html.raise_for_status()
        m_cfg = re.search(r"QuinceEPGStatic\s*=\s*(\{.*?\});", resp_html.text, re.DOTALL)
        if m_cfg:
            cfg = json.loads(m_cfg.group(1))
            if cfg.get("rest"):
                rest_base = cfg["rest"].rstrip("/") + "/semana"

            url_json = cfg.get("url")
            if url_json:
                resp_json = session.get(url_json, timeout=20)
                resp_json.raise_for_status()
                datos = resp_json.json()
                programas = datos.get("programas") or []
                fechas_presentes = {p.get("fecha") for p in programas}
                if fechas_objetivo.issubset(fechas_presentes):
                    return programas
    except (requests.RequestException, ValueError) as err:
        print(f"[Aviso] No se pudo usar el JSON estático ({err}). Consultando API REST...")

    # Respaldo con la API REST /wp-json/quince/v1/semana?fecha=YYYY-MM-DD
    acumulados = []
    fechas_cubiertas: set[str] = set()
    for fecha in sorted(fechas_objetivo):
        if fecha in fechas_cubiertas:
            continue
        resp_rest = session.get(rest_base, params={"fecha": fecha}, timeout=20)
        resp_rest.raise_for_status()
        datos_semana = resp_rest.json()
        for prog in datos_semana.get("programas") or []:
            acumulados.append(prog)
            if prog.get("fecha"):
                fechas_cubiertas.add(prog["fecha"])

    return acumulados


def obtener_parrilla_quinceucr(dias: int = DIAS_A_RECOPILAR) -> list[dict]:
    """Filtra y formatea los próximos N días de programación de Quince UCR."""
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/131.0.0.0 Safari/537.36"
        )
    }

    hoy_cr = datetime.now(TZ_CR).date()
    fechas_objetivo = {(hoy_cr + timedelta(days=i)).isoformat() for i in range(dias)}

    with requests.Session() as session:
        session.headers.update(headers)
        programas_fuente = obtener_programas_crudos(session, fechas_objetivo)

    vistos: set[tuple[str, str]] = set()
    resultado = []

    for item in programas_fuente:
        fecha = item.get("fecha")
        if fecha not in fechas_objetivo:
            continue

        nombre = re.sub(r"\s+", " ", (item.get("nombre") or "")).strip()
        inicio_raw = (item.get("inicio") or "").strip()
        fin_raw = (item.get("fin") or "").strip()
        if not nombre or not inicio_raw or not fin_raw:
            continue

        try:
            dt_inicio = datetime.fromisoformat(inicio_raw).astimezone(TZ_CR)
            dt_fin = datetime.fromisoformat(fin_raw).astimezone(TZ_CR)
        except ValueError:
            continue

        if dt_fin <= dt_inicio:
            continue

        clave = (dt_inicio.isoformat(), nombre.lower())
        if clave in vistos:
            continue
        vistos.add(clave)

        ficha = item.get("ficha") or {}
        sinopsis = re.sub(r"\s+", " ", (ficha.get("sinopsis") or "")).strip()
        imagen = (ficha.get("imagen") or "").strip()

        resultado.append(
            {
                "channel_id": CHANNEL_ID,
                "programa": nombre,
                "descripcion": sinopsis,
                "icono": imagen,
                "dt_inicio": dt_inicio,
                "inicio_xmltv": dt_inicio.strftime("%Y%m%d%H%M%S %z"),
                "fin_xmltv": dt_fin.strftime("%Y%m%d%H%M%S %z"),
            }
        )

    resultado.sort(key=lambda x: x["dt_inicio"])
    return resultado


def guardar_xmltv(programas: list[dict], ruta_archivo: str = ARCHIVO_SALIDA) -> None:
    tv = ET.Element(
        "tv",
        {
            "generator-info-name": "QuinceUCR-EPG",
            "source-info-url": URL_PROGRAMACION,
        },
    )

    canal = ET.SubElement(tv, "channel", {"id": CHANNEL_ID})
    display = ET.SubElement(canal, "display-name", {"lang": "es"})
    display.text = CHANNEL_NAME

    for item in programas:
        prog = ET.SubElement(
            tv,
            "programme",
            {
                "start": item["inicio_xmltv"],
                "stop": item["fin_xmltv"],
                "channel": item["channel_id"],
            },
        )
        title = ET.SubElement(prog, "title", {"lang": "es"})
        title.text = item["programa"]

        if item["descripcion"]:
            desc = ET.SubElement(prog, "desc", {"lang": "es"})
            desc.text = item["descripcion"]

        if item["icono"]:
            ET.SubElement(prog, "icon", {"src": item["icono"]})

    if hasattr(ET, "indent"):
        ET.indent(tv, space="  ")

    tree = ET.ElementTree(tv)
    tree.write(ruta_archivo, encoding="utf-8", xml_declaration=True)


if __name__ == "__main__":
    print(f"Obteniendo programación de {DIAS_A_RECOPILAR} días de Quince UCR...")
    parrilla = obtener_parrilla_quinceucr(DIAS_A_RECOPILAR)
    if not parrilla:
        print("No se pudo generar el EPG. Revisa la fuente de datos.")
        sys.exit(1)

    guardar_xmltv(parrilla, ARCHIVO_SALIDA)
    print(f"EPG generado con {len(parrilla)} programas en '{ARCHIVO_SALIDA}'.")
