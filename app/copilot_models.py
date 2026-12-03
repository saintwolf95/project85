"""Perfiles permitidos y tolerancia de acceso para los modelos del AI Copilot."""
import logging
import os
from hashlib import sha256
from typing import Any

from .llm_gateway import create_completion, create_text_response
from .copilot_telemetria import medicion, medir_modelo, medir_narracion_sol


logger = logging.getLogger(__name__)
FALLBACK_PREDETERMINADO = "gpt-6-luna"

COPILOT_MODEL_PROFILES = {
    "luna": {"model": "gpt-5.6-luna", "reasoning_effort": "none", "advanced": False},
    "terra": {"model": "gpt-5.6-terra", "reasoning_effort": "medium", "advanced": True},
    "sol": {"model": "gpt-5.6-sol", "reasoning_effort": "high", "advanced": True},
}
PERFILES_GEN6 = {
    "luna": ("gpt-6-luna", "low"),
    "terra": ("gpt-6.2-sol", "medium"),
    "sol": ("gpt-6.2-astra", "high"),
}
ESFUERZOS = {"none", "low", "medium", "high", "xhigh", "max"}
LEGACY_COPILOT_PREFERENCES = {
    "fast": "luna",
    "thinking": "terra",
    "ultra_thinking": "sol",
}


def generacion_copilot() -> str:
    return "6" if os.getenv("COPILOT_MODEL_GEN", "5").strip() == "6" else "5"


def continuidad_remota_habilitada() -> bool:
    return generacion_copilot() == "6" and os.getenv("COPILOT_PERSIST_REASONING", "").strip().lower() in {"1", "true"}


def _esfuerzo_compatible(modelo: str, esfuerzo: str) -> str:
    if esfuerzo == "none" and modelo.lower().startswith(("gpt-6-astra", "gpt-6.1-sol", "gpt-6.2-")):
        return "medium"
    return esfuerzo


def get_copilot_model_profile(model_preference: str) -> dict[str, str | bool]:
    """Normaliza preferencias heredadas y devuelve un perfil permitido."""
    profile_name = LEGACY_COPILOT_PREFERENCES.get(model_preference, model_preference)
    if profile_name not in COPILOT_MODEL_PROFILES:
        profile_name = "terra"
    perfil = dict(COPILOT_MODEL_PROFILES[profile_name])
    if generacion_copilot() == "6":
        modelo, esfuerzo = PERFILES_GEN6[profile_name]
        modelo = os.getenv(f"COPILOT_{profile_name.upper()}_MODEL", modelo).strip() or modelo
        configurable = os.getenv(f"COPILOT_{profile_name.upper()}_EFFORT", esfuerzo).strip().lower()
        perfil.update(model=modelo, reasoning_effort=_esfuerzo_compatible(modelo, configurable if configurable in ESFUERZOS else esfuerzo))
    return perfil


def _is_model_availability_error(error: Exception) -> bool:
    """Distingue una falta de acceso del resto de errores de la petición."""
    status_code = getattr(error, "status_code", None)
    message = str(error).lower()
    if status_code not in {400, 401, 403, 404}:
        return False
    codigo = getattr(error, "code", None)
    if codigo in {"model_not_found", "model_not_supported", "unsupported_model", "model_access_denied"}:
        return True
    return "model" in message and any(token in message for token in (
        "not found", "does not exist", "do not have access", "does not have access",
        "permission", "not available",
    ))


def _continuacion_expirada(error: Exception) -> bool:
    if getattr(error, "status_code", None) not in {400, 404}:
        return False
    mensaje = str(error).lower()
    return getattr(error, "code", None) in {"previous_response_not_found", "previous_response_expired"} or (
        "previous response" in mensaje and ("not found" in mensaje or "expired" in mensaje)
    ) or (getattr(error, "param", None) == "previous_response_id" and ("not found" in mensaje or "expired" in mensaje))


def _invocar_gen6(client, mensajes, modelo, esfuerzo, *, version_diccionario, permite_continuar, on_delta=None):
    turno = medicion.get()
    cabecera = mensajes[0]["content"] if mensajes and mensajes[0]["role"] == "developer" else ""
    version = sha256((version_diccionario or "").encode()).hexdigest()[:12]
    empresa = turno.empresa_id if turno else None
    opciones = {"store": False}
    if permite_continuar and modelo == "gpt-6.2-sol":
        opciones["service_tier"] = "fast" if os.getenv("COPILOT_NARRATIVE_TIER", "").strip().lower() == "fast" else "default"
    if on_delta is not None:
        opciones["on_delta"] = on_delta
    if version_diccionario and empresa is not None:
        opciones["prompt_cache_key"] = f"fivemin:copilot:{empresa}:{version}"
    puede = bool(permite_continuar and cabecera and turno and turno.puede_encadenar and continuidad_remota_habilitada())
    firma = sha256(f"{modelo}:{esfuerzo}:{version}:{cabecera}:{turno.alcance_remoto if turno else ''}".encode()).hexdigest()
    previo = (turno.anterior_remoto or {}) if puede else {}
    profundidad = 0
    if puede:
        opciones["store"] = True
        if any(modelo == nombre or modelo.startswith(nombre + "-") for nombre, _ in PERFILES_GEN6.values()):
            opciones["reasoning_context"] = "all_turns"
    if (previo.get("firma") == firma and isinstance(previo.get("id"), str) and previo["id"].startswith("resp_")
            and isinstance(previo.get("profundidad"), int) and 1 <= previo["profundidad"] < 3):
        opciones["previous_response_id"] = previo["id"]
        profundidad = previo["profundidad"]
    # El prefijo developer ya está en la cadena. Se reenvían las instrucciones
    # y evidencia dinámicas de hoy, nunca se sustituye el contrato validado.
    nuevos = [m for m in mensajes[1:-1] if m["role"] == "developer"] + mensajes[-1:] if profundidad else mensajes
    try:
        respuesta = create_text_response(client, model=modelo, messages=nuevos, effort=esfuerzo, **opciones)
    except Exception as error:
        if not profundidad or not _continuacion_expirada(error):
            raise
        opciones.pop("previous_response_id")
        respuesta = create_text_response(client, model=modelo, messages=mensajes, effort=esfuerzo, **opciones)
        profundidad = 0
    if puede and respuesta.status == "completed" and respuesta.id and respuesta.choices[0].message.content:
        turno.remoto = {"id": respuesta.id, "firma": firma, "profundidad": profundidad + 1}
    return respuesta


def create_copilot_completion(client: Any, messages: list[dict[str, str]], model_preference: str, *,
                              version_diccionario=None, permite_continuar=False, on_delta=None):
    """Ejecuta una completación únicamente con perfiles autorizados del Copilot."""
    profile = get_copilot_model_profile(model_preference)
    model_name = str(profile["model"])
    esfuerzo = str(profile["reasoning_effort"])
    gen6 = generacion_copilot() == "6"
    try:
        if gen6:
            response = _invocar_gen6(client, messages, model_name, esfuerzo,
                                    version_diccionario=version_diccionario, permite_continuar=permite_continuar,
                                    on_delta=on_delta)
        else:
            opciones = {"on_delta": on_delta} if on_delta is not None else {}
            response = create_completion(client, model=model_name, messages=messages, reasoning_effort=esfuerzo, **opciones)
        medir_modelo(response, model_name, esfuerzo)
        if permite_continuar:
            medir_narracion_sol(response, model_name)
        return response, model_name
    except Exception as error:
        fallback = os.getenv("COPILOT_MODEL_FALLBACK", FALLBACK_PREDETERMINADO).strip() or FALLBACK_PREDETERMINADO
        if model_name == fallback or not _is_model_availability_error(error):
            raise
        logger.warning("El modelo %s no está disponible; se usa %s", model_name, fallback)
        es_razonamiento = fallback.startswith(("gpt-6", "gpt-5.6"))
        opciones = {"reasoning_effort": _esfuerzo_compatible(fallback, "none")} if es_razonamiento else {"temperature": 0.0}
        if gen6 and es_razonamiento:
            response = _invocar_gen6(client, messages, fallback, opciones["reasoning_effort"],
                                    version_diccionario=version_diccionario, permite_continuar=False, on_delta=on_delta)
        else:
            if on_delta is not None:
                opciones["on_delta"] = on_delta
            response = create_completion(client, model=fallback, messages=messages, **opciones)
        medir_modelo(response, fallback, opciones.get("reasoning_effort"))
        return response, fallback
