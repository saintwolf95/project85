"""Acciones sobre evidencia firmada. Todas se compilan por las rutas existentes."""
import json
import os
from copy import deepcopy
from datetime import date
from math import isfinite

from .copilot_compiler import CATALOGOS, METRICAS, PlanSemantico
from .copilot_evidence import FILTROS

DIM = {"familia": "familia", "seccion": "sección", "cliente": "cliente", "sku": "SKU",
       "marca": "marca", "tipo_cliente": "tipo de cliente", "product_manager": "Product Manager",
       "comercial_cliente": "comercial asignado", "comercial_factura": "comercial de factura",
       "kd": "Kit Digital", "familia_marca": "familia/marca", "mes": "mes"}
ORIGENES = {"familia", "seccion", "cliente", "sku"}
CRUCES = {"familia": ("seccion", "marca", "sku", "cliente"),
          "seccion": ("marca", "sku", "cliente"),
          "cliente": ("familia", "seccion", "sku"),
          "sku": ("cliente", "comercial_factura")}
ALIASES = {"clientes_comparativa": "cliente", "top_productos": "sku", "top_caidas_sku": "sku",
           "fiscal_clientes": "cliente", "fiscal_secciones": "seccion"}
_CAMPO_DIM = {v[2]: k for k, v in CATALOGOS.items()} | {"nombre_cliente": "cliente"}
_MAX_FILAS = 50


def _fechas(obj):
    try:
        inicio, fin = [date.fromisoformat(obj[k]) for k in ("inicio", "fin")]
        return (inicio, fin) if inicio <= fin else None
    except (TypeError, ValueError, KeyError):
        return None


def _comparacion(tipo, fechas=None):
    return {"tipo": tipo, "desde": fechas[0].isoformat() if fechas else None,
            "hasta": fechas[1].isoformat() if fechas else None, "ejercicio": None}


def _periodo(fechas):
    return {"tipo": "fechas", "desde": fechas[0].isoformat(), "hasta": fechas[1].isoformat(),
            "anio": None, "mes": None, "dias": None, "corte": None}


def _agrupar(d, limite=None, orden=None):
    return {"dimension": d, "limite": limite, "orden": orden, "criterio": None}


def base_analitica(informe, contrato, ruta):
    """Proyecta el contrato de un resultado real; no usa su narración ni SQL."""
    if not contrato or contrato.get("tipo") not in {"ventas", "rentabilidad"} or contrato.get("medida") not in METRICAS:
        return None
    fechas = _fechas(informe.get("periodo_actual"))
    if not fechas:
        return None
    comparable = _fechas(informe.get("periodo_anterior"))
    params = {k: v for k, v in (contrato.get("parametros") or {}).items() if not k.startswith("fecha_") and k != "limite"}
    if any(k not in _CAMPO_DIM or not isinstance(v, str) or not v.strip() or len(v) > 160 for k, v in params.items()):
        return None  # No ocultar, omitir ni aproximar filtros fuera del compilador.
    filtros = {_CAMPO_DIM[k]: v for k, v in params.items()}
    if len(filtros) != len(params):
        return None
    medida = contrato["medida"]
    dims = contrato.get("dimensiones") or ([contrato["agrupacion"]] if contrato.get("agrupacion") else [])
    if not set(dims) <= DIM.keys():
        return None
    tipo = contrato.get("plan_respuesta") or {"kpi_simple": "kpi", "gerencial": "gerencial", "serie": "serie",
                                             "puente": "puente", "ranking": "ranking"}.get(ruta)
    if not tipo or tipo == "ranking" and not dims:
        tipo = "desglose" if dims else "kpi"
    if dims and tipo == "gerencial" and "marco_stock" in informe.get("resultados", {}):
        tipo = "desglose"
    if tipo == "puente" and not dims:
        dims = ["familia"]
    # Una ruta antigua de variación no firma su selector subidas/caídas.
    if not contrato.get("plan_respuesta") and any(k.startswith(("subidas_", "caidas_")) for k in informe.get("resultados", {})):
        sentidos = {k.split("_", 1)[0] for k in informe["resultados"] if k.startswith(("subidas_", "caidas_"))}
        tipo = "subidas_caidas"
        direccion = "ambas" if len(sentidos) == 2 else next(iter(sentidos))
    else:
        direccion = contrato.get("plan_direccion")
    limites = contrato.get("limites_dimensiones") or {}
    ordenes = contrato.get("ordenes_dimensiones") or {}
    plan = {
        "modo": "nuevo", "metricas": contrato.get("metricas_solicitadas") or [medida],
        "agrupaciones": [_agrupar(d, limites.get(d, contrato.get("limite") if len(dims) == 1 and d != "mes" else None),
                                  ordenes.get(d, contrato.get("orden") if len(dims) == 1 and d != "mes" else None)) for d in dims],
        "periodo": _periodo(fechas), "comparacion": _comparacion("explicita", comparable) if comparable else _comparacion("ninguna"),
        "filtros": [{"dimension": k, "operador": "in", "valores": [v]} for k, v in filtros.items()],
        "tipo_respuesta": tipo, "direccion": direccion, "ambiguedades": [], "fuera_de_alcance": None,
    }
    if tipo in {"puente", "subidas_caidas"}:
        for g in plan["agrupaciones"]:
            g["orden"], g["limite"] = None, g["limite"] if tipo == "subidas_caidas" else None
    try:
        return PlanSemantico.model_validate_json(json.dumps(plan, ensure_ascii=False)).model_dump(mode="json")
    except ValueError:
        return None


def _tipo_bloque(clave):
    if clave in ALIASES:
        return ALIASES[clave]
    for metrica in METRICAS:
        clave = clave.removeprefix(metrica + "_")
    for prefijo in ("impulsores_", "subidas_", "caidas_"):
        clave = clave.removeprefix(prefijo)
    return clave if clave in DIM else None


def _medida_bloque(clave, plan):
    return next((m for m in plan["metricas"] if clave.startswith(m + "_")), plan["metricas"][0])


def _fila(bloque, indice):
    return dict(zip((c["clave"] for c in bloque["columnas"]), bloque["filas"][indice]))


def _entidad(bloque, i):
    d = _tipo_bloque(bloque["clave"])
    if d not in ORIGENES:
        return None
    fila = _fila(bloque, i)
    graf = fila.get("agrupacion") or fila.get("referencia") or fila.get(d) or fila.get("entidad")
    nombre = fila.get("nombre") or graf
    if d == "sku":
        valor = fila.get("referencia") or fila.get("sku") or fila.get("codigo") or (str(graf).split(" · ", 1)[0] if graf and " · " in str(graf) else None)
    elif d == "cliente":
        valor = fila.get("codigo") or (str(graf).split(" · ", 1)[0] if graf and " · " in str(graf) else None)
    else:
        valor = graf
    if (not isinstance(valor, str) or not valor.strip() or len(valor) > 160
            or valor.lower().startswith("sin ") or valor.casefold() == "sin-cliente"):
        return None
    return d, valor, str(nombre or valor)[:150], str(graf or valor)[:180]


def _poner_filtro(plan, d, v):
    filtros = {f["dimension"]: f["valores"][0] for f in plan["filtros"]}
    if d in filtros and filtros[d] != v:
        return False  # No sustituir silenciosamente un filtro del usuario.
    filtros[d] = v
    plan["filtros"] = [{"dimension": k, "operador": "in", "valores": [valor]} for k, valor in filtros.items()]
    return True


def _analisis(plan, tipo, agrupaciones):
    plan["tipo_respuesta"], plan["agrupaciones"], plan["direccion"] = tipo, agrupaciones, None
    plan["metricas"] = plan["metricas"][:1]


def _meses(plan):
    a, b = [date.fromisoformat(plan["periodo"][k]) for k in ("desde", "hasta")]
    return (b.year - a.year) * 12 + b.month - a.month + 1


def acciones(informe):
    """Mapa reproducible de claves de UI a mutaciones, calculado en el servidor."""
    base = informe.get("contrato_interactivo")
    if not base:
        return {}, {"fijable": False, "filas": {}, "filtros": []}
    vista = informe["vista"]
    bloques = vista["bloques"]
    internas, filas, filtros = {}, {}, []

    def registrar(id_, etiqueta, texto, plan):
        internas[id_] = (texto, plan)
        return {"id": id_, "etiqueta": etiqueta, "texto": texto}

    for f in base["filtros"]:
        d, valor = f["dimension"], f["valores"][0]
        plan = deepcopy(base)
        plan["filtros"] = [filtro for filtro in plan["filtros"] if filtro["dimension"] != d]
        opcion = registrar(f"quitar.{d}", f"Quitar {DIM[d]}", f"Repetir sin el filtro {DIM[d]}: {valor}", plan)
        filtros.append({"nombre": FILTROS.get(CATALOGOS[d][2], DIM[d]), "valor": valor, "accion": opcion})

    candidatos = {"caida": [], "subida": [], "concentracion": [], "reintento": []}
    evidencia = informe.get("resultados", {})
    verificado = any(
        fila.get("comparacion_verificada") is True
        or (fila.get("variacion_absoluta") is not None and not fila.get("comparacion_provisional")
            and all(fila.get(campo) for campo in ("fecha_minima_actual", "fecha_maxima_actual",
                                                 "fecha_minima_anterior", "fecha_maxima_anterior")))
        for clave in ("total", "resumen") for fila in (evidencia.get(clave) or [])
    )
    for bi, bloque in enumerate(bloques):
        base_b = deepcopy(base)
        if ventana := _fechas(bloque.get("periodo_actual")):
            base_b["periodo"] = _periodo(ventana)
            comp = _fechas(bloque.get("periodo_anterior"))
            base_b["comparacion"] = _comparacion("explicita", comp) if comp else _comparacion("ninguna")
        base_b["metricas"] = [_medida_bloque(bloque["clave"], base)]
        if bloque["estado"] == "error":
            d = _tipo_bloque(bloque["clave"])
            if d and not base_b["metricas"][0].endswith("_pct"):
                p = deepcopy(base_b)
                _analisis(p, "serie" if d == "mes" else "desglose", [_agrupar(d)])
                if d == "mes" and _meses(p) > (50 if p["comparacion"]["tipo"] == "ninguna" else 12):
                    continue
            elif bloque["clave"] in {"total", "datos"}:
                p = deepcopy(base_b)
                _analisis(p, "kpi", [])
            else:
                continue
            id_ = f"reintentar.{bi}"
            registrar(id_, "Reintentar el bloque", f"Reintentar: {bloque['titulo']}", p)
            candidatos["reintento"].append((-bi, id_, bloque["titulo"]))
        if bloque["estado"] != "calculado":
            continue
        sin_porcentaje = not base_b["metricas"][0].endswith("_pct")
        for i in range(min(len(bloque["filas"]), _MAX_FILAS)):
            entidad = _entidad(bloque, i)
            if not entidad:
                continue
            d, valor, nombre, graf = entidad
            plan = deepcopy(base_b)
            if not _poner_filtro(plan, d, valor):
                continue
            prefijo = f"fila.{bi}.{i}"
            opts = []
            if sin_porcentaje:
                for g in CRUCES[d]:
                    p = deepcopy(plan)
                    _analisis(p, "desglose", [_agrupar(g)])
                    opts.append(registrar(f"{prefijo}.detalle.{g}", f"Ver detalle por {DIM[g]}",
                                          f"Detalle por {DIM[g]} de {DIM[d]} {nombre}", p))
            comp = deepcopy(plan)
            _analisis(comp, "kpi", [])
            comp["comparacion"] = _comparacion("yoy")
            if comp["metricas"][0] != "mgd_pct":
                opts.append(registrar(f"{prefijo}.fy", "Comparar con FY anterior",
                                      f"Comparar {DIM[d]} {nombre} con el mismo tramo del FY anterior", comp))
            max_meses = 50 if plan["comparacion"]["tipo"] == "ninguna" else 12
            if sin_porcentaje and _meses(plan) <= max_meses:
                p = deepcopy(plan)
                _analisis(p, "serie", [_agrupar("mes")])
                opts.append(registrar(f"{prefijo}.mes", "Ver evolución mensual", f"Evolución mensual de {DIM[d]} {nombre}", p))
            if d in {"familia", "seccion"} and plan["metricas"] == ["ventas_eur"] and len(plan["filtros"]) == 1:
                p = deepcopy(plan)
                _analisis(p, "puente", [_agrupar(d)])
                if p["comparacion"]["tipo"] == "ninguna":
                    p["comparacion"] = _comparacion("yoy")
                opts.append(registrar(f"{prefijo}.por_que", "¿Por qué ha cambiado?",
                                      f"Desglosar el cambio de {DIM[d]} {nombre} en precio, volumen y mix", p))
            else:
                opts.append({"id": None, "etiqueta": "¿Por qué ha cambiado?", "motivo": "No hay un puente compatible con esos filtros."})
            filas.setdefault(bloque["clave"], {})[str(i)] = {"nombre": nombre, "grafico": graf, "opciones": opts}
            f = _fila(bloque, i)
            cambio = next((f[k] for k in ("variacion_absoluta", "ventas_variacion_absoluta", "variacion_eur")
                           if type(f.get(k)) in (int, float) and isfinite(f[k])), None)
            comprobado = verificado and not bloque.get("periodo_actual") or bloque["clave"].startswith(("caidas_", "subidas_"))
            if (cambio and comprobado and plan["metricas"] == ["ventas_eur"]
                    and plan["comparacion"]["tipo"] != "ninguna" and not f.get("comparacion_provisional")):
                comp_real = deepcopy(plan)
                _analisis(comp_real, "kpi", [])
                if not comp_real["metricas"][0].endswith("_pct"):
                    id_ = f"{prefijo}.movimiento"
                    registrar(id_, "Ver la variación", f"Ver la variación de {DIM[d]} {nombre} en los períodos guardados", comp_real)
                    candidatos["subida" if cambio > 0 else "caida"].append((abs(cambio), id_, nombre))
        d = _tipo_bloque(bloque["clave"])
        if (d in ORIGENES and base["metricas"] == ["ventas_eur"] and
                not bloque.get("periodo_actual") and not bloque["clave"].startswith(("caidas_", "subidas_"))):
            _concentracion(bloque, bi, informe, base_b, registrar, candidatos)

    elegidos = []
    for categoria, opciones in candidatos.items():
        if opciones:
            _, id_, nombre = max(opciones)
            elegidos.append({"id": id_, "tipo": categoria, "nombre": nombre})
    return internas, {"fijable": True, "filas": filas, "filtros": filtros, "candidatos": elegidos}


def _concentracion(bloque, bi, informe, base, registrar, candidatos):
    comparando = base["comparacion"]["tipo"] != "ninguna"
    resultados = informe["resultados"]
    total = (resultados.get("total") or resultados.get("resumen") or [{}])[0]
    t = total.get("periodo_actual", total.get("ventas_periodo_actual")) if comparando else total.get("ventas_eur")
    if type(t) not in (int, float) or not isfinite(t) or t <= 0:
        return
    k = ("periodo_actual", "ventas_periodo_actual") if comparando else ("ventas_eur",)
    v = [next((f[c] for c in k if type(f.get(c)) in (int, float) and isfinite(f[c])), 0)
         for f in (_fila(bloque, i) for i in range(len(bloque["filas"])))]
    if len(v) < 3 or any(x < 0 for x in v):
        return
    peso = sum(sorted(v, reverse=True)[:3]) / t
    if .5 < peso <= 1:
        p = deepcopy(base)
        _analisis(p, "ranking", [_agrupar(_tipo_bloque(bloque["clave"]), 3, "desc")])
        id_ = f"concentracion.{bi}"
        registrar(id_, "Ver concentración", f"Ver los 3 primeros elementos de {bloque['titulo']}", p)
        candidatos["concentracion"].append((peso, id_, bloque["titulo"]))


_ROTULOS = {
    "caida": ("Revisar la mayor caída mostrada", "Ver la caída destacada"),
    "subida": ("Revisar la mayor subida mostrada", "Ver la subida destacada"),
    "concentracion": ("Ver el top 3: más de la mitad de las ventas", "Revisar la concentración en los 3 primeros"),
    "reintento": ("Reintentar el bloque que falló", "Volver a calcular el bloque fallido"),
}


def sugerir(candidatos):
    # El proveedor solo puede devolver IDs y variantes. Entidades y cifras
    # no salen del backend y el texto siempre corresponde al candidato real.
    opciones = [{"id": c["id"], "variante": 0} for c in candidatos[:3]]
    if candidatos and os.getenv("COPILOT_SUGGESTION_LUNA", "true").strip().lower() in {"1", "true", "yes"}:
        if seleccion := _redactar_con_luna(candidatos):
            opciones = seleccion
    indice = {c["id"]: c for c in candidatos}
    return [{"id": o["id"], "etiqueta": f"{_ROTULOS[indice[o['id']]['tipo']][o['variante']]} · {indice[o['id']]['nombre']}"}
            for o in opciones]


def _redactar_con_luna(candidatos):
    from .llm_gateway import get_openai_client
    ids = {c["id"] for c in candidatos}
    cliente = get_openai_client()
    if not cliente:
        return None
    try:
        timeout = float(os.getenv("COPILOT_SUGGESTION_LUNA_TIMEOUT", "1.2"))
        timeout = min(4.0, max(.25, timeout)) if isfinite(timeout) else 1.2
    except ValueError:
        timeout = 1.2
    try:
        r = cliente.with_options(timeout=timeout, max_retries=0).responses.create(
            model="gpt-6-luna", reasoning={"effort": "none"}, store=False, max_output_tokens=140,
            input=[{"role": "developer", "content": "Ordena hasta tres acciones de evidencia. Para cada ID elige "
                    "la variante de redacción 0 o 1. No añadas acciones, texto ni cifras."},
                   {"role": "user", "content": json.dumps([{"id": c["id"], "tipo": c["tipo"],
                      "variantes": _ROTULOS[c["tipo"]]} for c in candidatos], ensure_ascii=False)}],
            text={"format": {"type": "json_schema", "name": "sugerencias", "strict": True,
                             "schema": {"type": "object", "additionalProperties": False, "required": ["acciones"],
                 "properties": {"acciones": {"type": "array", "items": {"type": "object", "additionalProperties": False,
                   "required": ["id", "variante"], "properties": {"id": {"type": "string", "enum": sorted(ids)},
                                                                   "variante": {"type": "integer", "enum": [0, 1]}}}}}}}},
        )
        opciones = json.loads(r.output_text)["acciones"]
        if (not 1 <= len(opciones) <= 3 or len({o["id"] for o in opciones}) != len(opciones) or
                any(set(o) != {"id", "variante"} or o["id"] not in ids or type(o["variante"]) is not int
                    or o["variante"] not in (0, 1) for o in opciones)):
            return None
        return opciones
    except Exception:
        return None
