import { ErrorResumen, leerMedidaVisible, leerTablaCsv } from './csvPowerBi.ts';
import { cabecerasMedidas } from './exportacionPowerBi.ts';
export { ErrorResumen };

export const columnasResumen = [
  'tipo', 'clave', 'elemento', 'periodo', 'inicio_actual', 'corte_actual', 'inicio_anterior', 'corte_anterior', 'contexto',
  'ventas_actual', 'ventas_anterior', 'mg_actual', 'mg_anterior', 'mgd_actual', 'mgd_anterior',
  'pct_mg_actual', 'pct_mg_anterior', 'pct_mgd_actual', 'pct_mgd_anterior',
] as const;

type Columna = typeof columnasResumen[number];
export type Indicador = { etiqueta: string; unidad: 'eur' | 'pct'; actual: number | null; anterior: number | null };
export type Impacto = { clave: string; nombre: string; actual: number; anterior: number; diferencia: number };
export type Periodo = { inicio: string; corte: string; ejercicio: string };
type OrigenRango = 'periodo' | 'fechas' | 'sin-periodo';
export type ResumenVista = {
  periodo: string | null;
  origen: OrigenRango;
  actual: Periodo;
  anterior: Periodo | null;
  contexto: string;
  indicadores: Indicador[];
  impactos: Impacto[];
};

const invalido = () => new ErrorResumen('El visual no devolvió un resumen verificable. Comprueba su configuración en Power BI.');

// Enteros canónicos: céntimos para euros y centésimas de punto para ratios.
function leerEntero(valor: string): number | null {
  if (!valor) return null;
  if (!/^-?\d{1,15}$/.test(valor)) throw invalido();
  return Number(valor);
}

function leerFecha(valor: string): Date {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(valor)) throw invalido();
  const fecha = new Date(`${valor}T00:00:00Z`);
  if (!Number.isFinite(fecha.getTime()) || fecha.toISOString().slice(0, 10) !== valor) throw invalido();
  return fecha;
}

function leerPeriodo(inicio: string, corte: string): Periodo {
  const fechaInicio = leerFecha(inicio);
  const fechaCorte = leerFecha(corte);
  if (inicio > corte || fechaInicio.getUTCFullYear() < 2000 || fechaCorte.getUTCFullYear() > 2100) throw invalido();
  const fiscal = (fecha: Date) => fecha.getUTCFullYear() - (fecha.getUTCMonth() < 4 ? 1 : 0);
  const primero = fiscal(fechaInicio), ultimo = fiscal(fechaCorte);
  return { inicio, corte, ejercicio: primero === ultimo ? `FY${primero}` : `FY${primero}–FY${ultimo}` };
}

function corteEquivalente(corte: string): string {
  const fecha = leerFecha(corte);
  const anio = fecha.getUTCFullYear() - 1;
  const mes = fecha.getUTCMonth();
  const ultimoDia = new Date(Date.UTC(anio, mes + 1, 0)).getUTCDate();
  return new Date(Date.UTC(anio, mes, Math.min(ultimoDia, fecha.getUTCDate()))).toISOString().slice(0, 10);
}

function equivalente(anterior: Periodo, actual: Periodo, rangoEfectivo: boolean): boolean {
  if (anterior.inicio !== corteEquivalente(actual.inicio)) return false;
  const esperado = corteEquivalente(actual.corte);
  if (anterior.corte === esperado) return true;
  // SAMEPERIODLASTYEAR puede extender el fin de febrero al día 29 si se seleccionaron sus dos últimos días.
  return rangoEfectivo && actual.corte.endsWith('-02-28') && actual.inicio <= `${actual.corte.slice(0, 4)}-02-27` &&
    anterior.corte === `${esperado.slice(0, 4)}-02-29`;
}

function leerContexto(texto: string): { rangoEfectivo: boolean; origen: OrigenRango; campos: Partial<Record<Columna, string>> } {
  const partes = texto.split('|').map(parte => parte.trim());
  if (partes[0] !== 'v2') {
    if (partes.length !== 5) throw invalido();
    const [periodo, inicio_actual, corte_actual, inicio_anterior, corte_anterior] = partes;
    return { rangoEfectivo: false, origen: 'periodo', campos: { periodo, inicio_actual, corte_actual, inicio_anterior, corte_anterior } };
  }
  if (partes.length === 2) {
    switch (partes[1]) {
      case 'sin-fechas': throw new ErrorResumen('No hay fechas que coincidan con los filtros de período y calendario.');
      case 'discontinuo': throw new ErrorResumen('Las fechas filtradas no forman un rango continuo. Selecciona un solo tramo para resumirlo.');
      case 'varios': throw new ErrorResumen('Hay más de un período seleccionado. Elige uno o usa solo el selector de fechas.');
    }
  }
  if (partes.length !== 7) throw invalido();
  const [, origen, periodo, inicio_actual, corte_actual, inicio_anterior, corte_anterior] = partes;
  if ((origen !== 'periodo' && origen !== 'fechas' && origen !== 'sin-periodo') ||
      (origen === 'periodo' ? !periodo || periodo.length > 100 || /\p{Cc}/u.test(periodo) : !!periodo)) throw invalido();
  return { rangoEfectivo: true, origen, campos: { periodo, inicio_actual, corte_actual, inicio_anterior, corte_anterior } };
}

export function leerResumenVista(datos: string): ResumenVista {
  let tabla;
  try { tabla = leerTablaCsv(datos, 32_000); } catch { throw invalido(); }
  const { nombres, registros: filas } = tabla;
  const indices = new Map(nombres.map((nombre, i) => [nombre, i]));
  const camposSinHistorico = ['mgd_anterior', 'pct_mgd_anterior'];
  const alias = (campo: Columna) => campo in cabecerasMedidas ? cabecerasMedidas[campo as keyof typeof cabecerasMedidas] : campo;
  const columnasVisibles = columnasResumen.filter(campo => !camposSinHistorico.includes(campo)).map(alias);
  const canonico = indices.size === columnasResumen.length && columnasResumen.every(campo => indices.has(campo));
  const visible = indices.size === columnasVisibles.length && columnasVisibles.every(campo => indices.has(campo));
  if (!canonico && !visible) throw invalido();
  if (filas.length < 1 || filas.length > 6) throw invalido();

  const leer = (fila: string[], columna: Columna) => (fila[indices.get(visible ? alias(columna) : columna) ?? -1] ?? '').trim();
  const medida = (valor: string, unidad: Indicador['unidad']) =>
    visible ? leerMedidaVisible(valor, unidad) : leerEntero(valor);
  return validarResumen(filas, leer, medida);
}

export function leerResumenDosVisuales(datosTotales: string, datosClientes: string | null): ResumenVista {
  const totales = leerTablaCsv(datosTotales, 32_000);
  const encabezadoContexto = 'contexto copilot';
  const encabezadosTotales = [...Object.values(cabecerasMedidas), encabezadoContexto];
  if (totales.registros.length !== 1 || totales.nombres.length !== encabezadosTotales.length ||
      !encabezadosTotales.every(nombre => totales.nombres.includes(nombre))) throw invalido();
  const leerTotal = (nombre: string) => totales.registros[0][totales.nombres.indexOf(nombre)].trim();
  const { rangoEfectivo, origen, campos } = leerContexto(leerTotal(encabezadoContexto));
  const filaTotal: Partial<Record<Columna, string>> = {
    tipo: 'total', ...campos,
    contexto: 'Fechas informadas por el visual de totales. No se detallan aquí los demás filtros.',
  };
  for (const [columna, alias] of Object.entries(cabecerasMedidas)) filaTotal[columna as Columna] = leerTotal(alias);

  const filas = [filaTotal];
  if (datosClientes !== null) {
    const clientes = leerTablaCsv(datosClientes, 32_000);
    const campos = ['clientepk', 'nombre cliente', 'ventas', 'ventas e-1'] as const;
    if (clientes.registros.length > 5 || clientes.nombres.length !== campos.length ||
        !campos.every(campo => clientes.nombres.includes(campo))) throw invalido();
    for (const fila of clientes.registros) {
      const leer = (campo: typeof campos[number]) => fila[clientes.nombres.indexOf(campo)].trim();
      filas.push({
        tipo: 'cliente', clave: leer('clientepk'), elemento: leer('nombre cliente'),
        ventas_actual: leer('ventas'), ventas_anterior: leer('ventas e-1'),
      });
    }
  }
  return validarResumen(filas, (fila, columna) => fila[columna] ?? '', leerMedidaVisible, rangoEfectivo, origen);
}

function validarResumen<T>(
  filas: T[], leer: (fila: T, columna: Columna) => string,
  medida: (valor: string, unidad: Indicador['unidad']) => number | null,
  rangoEfectivo = false, origen: OrigenRango = 'periodo',
): ResumenVista {
  const totales = filas.filter(fila => leer(fila, 'tipo') === 'total');
  if (totales.length !== 1) throw invalido();
  const [total] = totales;
  const periodo = leer(total, 'periodo') || null;
  const actual = leerPeriodo(leer(total, 'inicio_actual'), leer(total, 'corte_actual'));
  if (!rangoEfectivo && periodo !== 'RollingMonth') {
    if (periodo !== 'CurrentYTD FY' && periodo !== 'Current FY') throw invalido();
    const anio = leerFecha(actual.inicio).getUTCFullYear();
    if (actual.inicio !== `${anio}-05-01` || actual.corte > `${anio + 1}-04-30` ||
        (periodo === 'Current FY' && actual.corte !== `${anio + 1}-04-30`)) throw invalido();
  }
  const inicioAnterior = leer(total, 'inicio_anterior');
  const corteAnterior = leer(total, 'corte_anterior');
  const informado = (inicioAnterior || corteAnterior) ? leerPeriodo(inicioAnterior, corteAnterior) : null;
  const anterior = informado && equivalente(informado, actual, rangoEfectivo) ? informado : null;
  if (!rangoEfectivo && informado && !anterior) throw invalido();
  const contexto = leer(total, 'contexto');
  if (!contexto || contexto.length > 500) throw invalido();

  const indicador = (etiqueta: string, unidad: Indicador['unidad'], campo: 'ventas' | 'mg' | 'mgd' | 'pct_mg' | 'pct_mgd'): Indicador => {
    const valorAnterior = rangoEfectivo && !anterior ? null : medida(leer(total, `${campo}_anterior`), unidad);
    if (valorAnterior !== null && !anterior) throw invalido();
    return { etiqueta, unidad, actual: medida(leer(total, `${campo}_actual`), unidad), anterior: valorAnterior };
  };
  const indicadores = [
    indicador('Ventas', 'eur', 'ventas'), indicador('Margen bruto', 'eur', 'mg'), indicador('MGD', 'eur', 'mgd'),
    indicador('%MG', 'pct', 'pct_mg'), indicador('%MGD', 'pct', 'pct_mgd'),
  ];
  if (!rangoEfectivo && indicadores[0].actual === null) throw invalido();

  const claves = new Set<string>();
  const impactos = filas.filter(fila => fila !== total).map(fila => {
    const clave = leer(fila, 'clave');
    const nombre = leer(fila, 'elemento');
    const valorActual = medida(leer(fila, 'ventas_actual'), 'eur');
    const valorAnterior = medida(leer(fila, 'ventas_anterior'), 'eur');
    if (leer(fila, 'tipo') !== 'cliente' || !anterior || indicadores[0].actual === null || indicadores[0].anterior === null || !clave || clave.length > 80 ||
        claves.has(clave) || !nombre || nombre.length > 180 || valorActual === null || valorAnterior === null) throw invalido();
    claves.add(clave);
    return { clave, nombre, actual: valorActual, anterior: valorAnterior, diferencia: valorActual - valorAnterior };
  }).filter(fila => fila.diferencia !== 0)
    .sort((a, b) => Math.abs(b.diferencia) - Math.abs(a.diferencia) || a.clave.localeCompare(b.clave, 'es'));

  return { periodo, origen, actual, anterior, contexto, indicadores, impactos };
}

const euros = new Intl.NumberFormat('es-ES', { style: 'currency', currency: 'EUR', maximumFractionDigits: 0 });
const decimal = new Intl.NumberFormat('es-ES', { maximumFractionDigits: 2 });
export const fechaCorta = (valor: string) => valor.split('-').reverse().join('/');
export const etiquetaPeriodo = ({ periodo, origen }: ResumenVista) =>
  periodo ?? (origen === 'fechas' ? 'Rango personalizado' : 'Sin período predefinido');
export const formatoValor = (valor: number | null, unidad: Indicador['unidad']) =>
  valor === null ? 'N/D' : unidad === 'eur' ? euros.format(valor / 100) : `${decimal.format(valor / 100)} %`;

export function variacion(indicador: Indicador) {
  const { actual, anterior, unidad } = indicador;
  if (actual === null || anterior === null) return { diferencia: null, etiqueta: 'N/D', relativa: null };
  const diferencia = actual - anterior;
  const signo = diferencia > 0 ? '+' : diferencia < 0 ? '−' : '';
  const importe = unidad === 'eur' ? (diferencia && Math.abs(diferencia) < 50 ? '<1 €' : euros.format(Math.abs(diferencia) / 100)) : `${decimal.format(Math.abs(diferencia) / 100)} p. p.`;
  const relativa = unidad === 'eur' && anterior > 0 ? `${signo}${decimal.format(100 * Math.abs(diferencia) / anterior)} %` : null;
  return { diferencia, etiqueta: `${signo}${importe}`, relativa };
}

export function desgloseImpactos({ anterior, indicadores, impactos }: ResumenVista) {
  const total = variacion(indicadores[0]).diferencia;
  if (!anterior || total === null || !impactos.length) return null;
  const subidas = impactos.filter(cliente => cliente.diferencia > 0);
  const caidas = impactos.filter(cliente => cliente.diferencia < 0);
  const saldo = impactos.reduce((suma, cliente) => suma + cliente.diferencia, 0);
  return { subidas, caidas, total, saldo, resto: total - saldo };
}

const magnitudEuros = (diferencia: number) =>
  Math.abs(diferencia) < 50 ? 'menos de 1 €' : formatoValor(Math.abs(diferencia), 'eur');

export function titularResumen(resumen: ResumenVista): string {
  const [indicadorVentas, indicadorMargen, , porcentajeMargen] = resumen.indicadores;
  if (indicadorVentas.actual === null) return 'El visual no devolvió un importe de ventas para las fechas efectivas.';
  const ventas = variacion(indicadorVentas);
  const margen = variacion(indicadorMargen);
  if (ventas.diferencia === null) return 'Así va el período seleccionado. No hay un dato comparable de ventas para el mismo tramo del año anterior.';
  const direccion = ventas.diferencia > 0 ? 'suben' : ventas.diferencia < 0 ? 'bajan' : 'se mantienen';
  const importe = ventas.diferencia ? ` ${magnitudEuros(ventas.diferencia)}` : '';
  const detalleMargen = margen.diferencia === null ? '' : margen.diferencia === 0 ? ' El margen bruto se mantiene.' :
    ` El margen bruto ${margen.diferencia > 0 ? 'mejora' : 'baja'} en ${magnitudEuros(margen.diferencia)}.`;
  // El modelo puede devolver 0 % por división sin ventas; no narrarlo como cambio de rentabilidad.
  const cambioPct = indicadorVentas.actual !== 0 && indicadorVentas.anterior !== 0
    ? variacion(porcentajeMargen) : null;
  const detallePct = cambioPct?.diferencia ? ` La tasa de margen varía ${cambioPct.etiqueta}.` : '';
  return `Para las fechas efectivas, las ventas ${direccion}${importe} frente al tramo comparable del año anterior.${detalleMargen}${detallePct}`;
}
