import { ErrorResumen, leerResumenDosVisuales, leerResumenVista } from './resumenVista.ts';

export type FuenteResumen = {
  paginaActiva(): Promise<{ nombre: string; titulo: string; leerVisual(nombre: string, limite: number): Promise<string | null> }>;
  estadoVista(): Promise<string | undefined>;
};

export async function capturarResumen(
  fuente: FuenteResumen, pagina: string, visual: string, vigente: () => boolean,
  visualClientes?: string, tituloEsperado: '05 Ventas Det.' | 'Prueba Copilot' = '05 Ventas Det.',
) {
  const activa = await fuente.paginaActiva();
  if (activa.nombre !== pagina || activa.titulo.trim() !== tituloEsperado) {
    throw new ErrorResumen(`Abre «${tituloEsperado}» en Power BI para explicar esa vista.`);
  }
  const anterior = await fuente.estadoVista();
  if (!anterior || !vigente()) throw new ErrorResumen('No se pudo verificar el estado de la vista. Inténtalo cuando termine de cargar.');
  const datos = await activa.leerVisual(visual, visualClientes ? 2 : 7);
  if (datos === null) throw new ErrorResumen('No está disponible el visual autorizado para el resumen de esta página.');
  const comprobarVista = async () => {
    const [posterior, paginaFinal] = await Promise.all([fuente.estadoVista(), fuente.paginaActiva()]);
    if (!posterior) throw new ErrorResumen('No se pudieron comprobar los filtros de Power BI.');
    if (!vigente() || paginaFinal.nombre !== pagina || paginaFinal.titulo.trim() !== tituloEsperado || anterior !== posterior) {
      throw new ErrorResumen('Cambió la vista durante la lectura. Vuelve a solicitar el resumen con los filtros definitivos.');
    }
  };
  await comprobarVista();
  let resumen = visualClientes ? leerResumenDosVisuales(datos, null) : leerResumenVista(datos);
  if (visualClientes && resumen.anterior && resumen.indicadores[0].actual !== null && resumen.indicadores[0].anterior !== null) {
    // Exportar en serie. La sexta fila es un testigo de una tabla sin Top 5, no se usa en el ranking.
    const clientes = await activa.leerVisual(visualClientes, 6);
    await comprobarVista();
    if (clientes === null) throw new ErrorResumen('No está disponible el visual autorizado de clientes en esta página.');
    resumen = leerResumenDosVisuales(datos, clientes);
  }
  return { resumen, titulo: activa.titulo, fecha: new Date(), estado: anterior };
}
