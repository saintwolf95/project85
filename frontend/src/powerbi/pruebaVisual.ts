import { leerTablaCsv } from './csvPowerBi.ts';

type Visual = { name: string; title: string; type: string };
export type ResultadoPrueba = 'lectura' | 'sin-filas' | 'csv-no-verificado' | 'lectura-rechazada' |
  'visual-no-encontrado' | 'ventas-no-identificada' | 'ventas-sin-importe' | 'varias-filas';

// G01, página 05 Ventas Det. Visual comprobado en la definición local del informe.
export const paginaDiagnostico = '05 Ventas Det.';
const idTablaPM = 'a64e675544059f2b910c';
const tituloTablaPM = 'detalle ventas por pm';

export async function probarVisual<T extends Visual>(visuales: readonly T[], exportarUnaFila: (visual: T) => Promise<string>): Promise<ResultadoPrueba> {
  const tablas = visuales.filter(visual => visual.type === 'tableEx' &&
    (visual.name === idTablaPM || visual.title?.trim().toLowerCase() === tituloTablaPM));
  if (tablas.length !== 1) return 'visual-no-encontrado';

  let datos: string;
  try { datos = await exportarUnaFila(tablas[0]); } catch { return 'lectura-rechazada'; }
  if (typeof datos !== 'string') return 'csv-no-verificado';
  if (!datos.trim()) return 'sin-filas';

  // El visual original repite encabezados como Uds y %. Relajar solo el diagnóstico;
  // el lector que produce el resumen sigue exigiendo encabezados únicos.
  const candidatos = [];
  for (const separador of [',', ';', '\t'] as const) {
    try {
      const tabla = leerTablaCsv(datos, 32_000, { separador });
      if (tabla.nombres.length > 1) candidatos.push(tabla);
    } catch { /* Otro separador o un formato distinto de CSV. */ }
  }
  if (candidatos.length !== 1) return 'csv-no-verificado';
  const [{ nombres, registros }] = candidatos;
  if (!registros.length) return 'sin-filas';
  if (registros.length !== 1) return 'varias-filas';
  const ventas = nombres.flatMap((nombre, indice) =>
    /^(?:ventas|\[ventas\]|(?:medidas|'medidas')\[ventas\]|medidas\.ventas)$/i.test(nombre) ? [indice] : []);
  if (ventas.length !== 1) return 'ventas-no-identificada';
  const importe = registros[0][ventas[0]].trim();
  // Solo constatar la presencia de un número. No interpretar su escala ni mostrarlo.
  return /^[-−]?(?:\d+(?:[.,]\d+)?|\d{1,3}(?:\.\d{3})+(?:,\d+)?|\d{1,3}(?:,\d{3})+(?:\.\d+)?)\s*€?$/.test(importe)
    ? 'lectura' : 'ventas-sin-importe';
}
