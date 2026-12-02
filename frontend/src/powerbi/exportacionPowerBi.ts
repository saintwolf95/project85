import { ErrorResumen, leerMedidaVisible, leerTablaCsv } from './csvPowerBi.ts';
import type { Impacto, Indicador } from './resumenVista.ts';

export const cabecerasMedidas = {
  ventas_actual: 'ventas', ventas_anterior: 'ventas e-1',
  mg_actual: 'margen', mg_anterior: 'margen e-1',
  mgd_actual: 'mgd', pct_mg_actual: '% mg', pct_mg_anterior: '% mg e-1', pct_mgd_actual: '% mgd',
} as const;

const cabecerasCliente = ['clientepk', 'nombre cliente', 'ventas', 'ventas e-1'];
const columnasMedidas = Object.values(cabecerasMedidas);
const exportacionInvalida = () => new ErrorResumen('El archivo no coincide con la exportación esperada de Power BI.');

// Exportación manual de control: devuelve únicamente indicadores, sin atribuirles fechas o filtros.
export function leerTotalesExportados(datos: string): Indicador[] {
  const { nombres, registros } = leerTablaCsv(datos, 32_000);
  if (registros.length !== 1 || nombres.length !== columnasMedidas.length ||
      columnasMedidas.some(nombre => !nombres.includes(nombre))) throw exportacionInvalida();
  const leer = (nombre: string, unidad: Indicador['unidad']) =>
    leerMedidaVisible(registros[0][nombres.indexOf(nombre)], unidad);
  return [
    { etiqueta: 'Ventas', unidad: 'eur', actual: leer('ventas', 'eur'), anterior: leer('ventas e-1', 'eur') },
    { etiqueta: 'Margen bruto', unidad: 'eur', actual: leer('margen', 'eur'), anterior: leer('margen e-1', 'eur') },
    { etiqueta: 'MGD', unidad: 'eur', actual: leer('mgd', 'eur'), anterior: null },
    { etiqueta: '%MG', unidad: 'pct', actual: leer('% mg', 'pct'), anterior: leer('% mg e-1', 'pct') },
    { etiqueta: '%MGD', unidad: 'pct', actual: leer('% mgd', 'pct'), anterior: null },
  ];
}

// Solo diagnóstico local de la exportación de detalle; no se usa para leer miles de filas en el visor.
export function leerClientesExportados(datos: string) {
  const { nombres, registros } = leerTablaCsv(datos, 2_000_000);
  if (registros.length > 30_000 || ![4, 10].includes(nombres.length) ||
      cabecerasCliente.some(nombre => !nombres.includes(nombre)) ||
      nombres.some(nombre => !cabecerasCliente.includes(nombre) && !columnasMedidas.some(medida => medida === nombre))) throw exportacionInvalida();

  const claves = new Set<string>();
  const comparables: Impacto[] = [];
  let sinComparacion = 0;
  const [colClave, colNombre, colActual, colAnterior] = cabecerasCliente.map(nombre => nombres.indexOf(nombre));
  for (const fila of registros) {
    const clave = fila[colClave].trim();
    const nombre = fila[colNombre].trim();
    if (!clave || !nombre || claves.has(clave)) throw exportacionInvalida();
    claves.add(clave);
    const actual = leerMedidaVisible(fila[colActual], 'eur');
    const anterior = leerMedidaVisible(fila[colAnterior], 'eur');
    if (actual === null || anterior === null) sinComparacion++;
    else if (actual !== anterior) comparables.push({ clave, nombre, actual, anterior, diferencia: actual - anterior });
  }
  comparables.sort((a, b) => Math.abs(b.diferencia) - Math.abs(a.diferencia) || a.clave.localeCompare(b.clave, 'es'));
  return { totalClientes: claves.size, sinComparacion, impactosComparables: comparables.slice(0, 5) };
}
