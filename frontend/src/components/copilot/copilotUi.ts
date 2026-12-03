import type { CopilotAccion, CopilotInteraccion } from '../../services/api';

export function filasDeGrafico(interaccion: CopilotInteraccion | undefined, etiquetas: string[]) {
  const filas = Object.values(interaccion?.filas ?? {}).flatMap(Object.values);
  return etiquetas.flatMap(etiqueta => {
    const candidatas = filas.filter(fila => fila.grafico === etiqueta);
    return candidatas.length === 1 ? [[etiqueta, candidatas[0]] as const] : [];
  });
}

export function turnoParaAccion(messageId: number, accion: CopilotAccion) {
  return Number.isSafeInteger(messageId) && messageId > 0 && accion.id
    ? { accion_message_id: messageId, accion_id: accion.id }
    : null;
}

export function alPulsarEscape(evento: Pick<KeyboardEvent, 'key'>, cerrar: () => void) {
  if (evento.key === 'Escape') cerrar();
}

export function relojEnvio() {
  return performance.now();
}

export function suscribirPreferencias(cambio: () => void) {
  window.addEventListener('storage', cambio);
  return () => window.removeEventListener('storage', cambio);
}
