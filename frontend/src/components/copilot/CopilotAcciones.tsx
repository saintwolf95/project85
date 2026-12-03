import { useId, useLayoutEffect, useRef, useState } from 'react';
import type { CopilotAccion, CopilotFilaInteractiva } from '../../services/api';
import { alPulsarEscape } from './copilotUi';

export function OpcionesCopilot({ fila, elegir, deshabilitado }: {
  fila: CopilotFilaInteractiva;
  elegir: (accion: CopilotAccion) => void;
  deshabilitado?: boolean;
}) {
  return (
    <ul className="min-w-52 space-y-1 py-1 text-left" aria-label={`Acciones de ${fila.nombre}`}>
      {fila.opciones.map((opcion, i) => (
        <li key={opcion.id ?? i}>
          <button type="button" disabled={deshabilitado || !opcion.id} onClick={() => elegir(opcion)}
            className="block min-h-9 w-full rounded px-2 text-left text-xs hover:bg-blue-50 focus-visible:outline-2 disabled:opacity-50 dark:hover:bg-slate-800">
            {opcion.etiqueta}{opcion.motivo && <span className="block text-[10px]">{opcion.motivo}</span>}
          </button>
        </li>
      ))}
    </ul>
  );
}

export function MenuFilaCopilot({ fila, elegir, deshabilitado }: {
  fila: CopilotFilaInteractiva;
  elegir: (accion: CopilotAccion) => void;
  deshabilitado?: boolean;
}) {
  const [abierto, setAbierto] = useState(false);
  const id = useId();
  const contenedor = useRef<HTMLDivElement>(null);
  const disparador = useRef<HTMLButtonElement>(null);
  useLayoutEffect(() => {
    const panel = contenedor.current;
    if (!abierto || !panel) return;
    panel.querySelector<HTMLButtonElement>('ul button:not(:disabled)')?.focus();
    const teclado = (evento: KeyboardEvent) => alPulsarEscape(evento, () => {
      setAbierto(false);
      disparador.current?.focus();
    });
    panel.addEventListener('keydown', teclado);
    return () => panel.removeEventListener('keydown', teclado);
  }, [abierto]);
  return (
    <div ref={contenedor} className="min-w-24">
      <button ref={disparador} type="button" disabled={deshabilitado} aria-expanded={abierto} aria-controls={id}
        onClick={() => setAbierto(actual => !actual)}
        className="min-h-9 rounded px-1 py-1 text-xs text-[#0071e3] focus-visible:outline-2 dark:text-brand-cyan"
        aria-label={`Acciones de ${fila.nombre}`}>Explorar</button>
      <div id={id} hidden={!abierto}>
        <OpcionesCopilot fila={fila} elegir={elegir} deshabilitado={deshabilitado} />
      </div>
    </div>
  );
}
