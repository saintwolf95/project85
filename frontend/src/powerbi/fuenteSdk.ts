import { models } from 'powerbi-client';
import type { Report } from 'powerbi-client';
import type { FuenteResumen } from './fuenteResumen.ts';
import { leerEstadoVista } from './estadoVista.ts';

// Obtener datos resumidos únicamente de los visuales cuyos identificadores pide el llamante.
export function fuenteInforme(informe: Report, visualesAutorizados: readonly string[]): FuenteResumen {
  return {
    paginaActiva: async () => {
      const pagina = await informe.getActivePage();
      return {
        nombre: pagina.name,
        titulo: pagina.displayName,
        leerVisual: async (nombre, limite) => {
          const visual = (await pagina.getVisuals()).find(item => item.name === nombre);
          if (!visual) return null;
          return (await visual.exportData(models.ExportDataType.Summarized, limite)).data;
        },
      };
    },
    estadoVista: () => leerEstadoVista(informe, visualesAutorizados),
  };
}
