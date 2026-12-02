import { ErrorResumen } from './resumenVista.ts';

// Los renderizados también ocurren sin cambios de selección y no invalidan una lectura.
export const eventosCambioVista = ['pageChanged', 'bookmarkApplied', 'dataSelected', 'visualClicked'] as const;

type VisualEstado = {
  name: string;
  type: string;
  getFilters(): Promise<readonly unknown[]>;
  getSlicerState(): Promise<{ filters: readonly unknown[] }>;
};
type FuenteEstado = {
  getFilters(): Promise<readonly unknown[]>;
  getActivePage(): Promise<{
    name: string;
    getFilters(): Promise<readonly unknown[]>;
    getVisuals(): Promise<readonly VisualEstado[]>;
  }>;
};

function estable(valor: unknown): string {
  if (Array.isArray(valor)) return `[${valor.map(estable).join(',')}]`;
  if (valor && typeof valor === 'object') {
    const campos = Object.entries(valor).filter(([, dato]) => dato !== undefined)
      .sort(([a], [b]) => a < b ? -1 : a > b ? 1 : 0);
    return `{${campos.map(([clave, dato]) => `${JSON.stringify(clave)}:${estable(dato)}`).join(',')}}`;
  }
  return JSON.stringify(valor) ?? 'null';
}

function filtrosEstables(filtros: readonly unknown[]) {
  if (!Array.isArray(filtros)) throw new Error();
  return filtros.map(estable).sort();
}

export async function leerEstadoVista(informe: FuenteEstado, visualesAutorizados: readonly string[]) {
  try {
    const pagina = await informe.getActivePage();
    const [filtrosInforme, filtrosPagina, visuales] = await Promise.all([
      informe.getFilters(), pagina.getFilters(), pagina.getVisuals(),
    ]);
    const objetivos = visualesAutorizados.map(nombre => visuales.find(visual => visual.name === nombre));
    if (objetivos.some(visual => !visual) || visuales.some(visual => /slicer/i.test(visual.type) && visual.type !== 'slicer')) throw new Error();
    const [segmentadores, especificos] = await Promise.all([
      Promise.all(visuales.filter(visual => visual.type === 'slicer').map(async visual =>
        [visual.name, filtrosEstables((await visual.getSlicerState()).filters)] as const)),
      Promise.all(objetivos.map(async visual => [visual!.name, filtrosEstables(await visual!.getFilters())] as const)),
    ]);
    return estable({
      pagina: pagina.name, informe: filtrosEstables(filtrosInforme), filtrosPagina: filtrosEstables(filtrosPagina),
      segmentadores: Object.fromEntries(segmentadores), visuales: Object.fromEntries(especificos),
    });
  } catch {
    throw new ErrorResumen('No se pudieron comprobar los filtros o segmentadores de Power BI. No se combinó ninguna lectura.');
  }
}
