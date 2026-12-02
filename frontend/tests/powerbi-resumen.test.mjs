import assert from 'node:assert/strict';
import { test } from 'node:test';
import { columnasResumen, desgloseImpactos, etiquetaPeriodo, leerResumenDosVisuales, leerResumenVista, titularResumen, variacion, formatoValor } from '../src/powerbi/resumenVista.ts';
import { capturarResumen } from '../src/powerbi/fuenteResumen.ts';
import { configurarPiloto, enlaceInforme, idInforme } from '../src/powerbi/informe.ts';
import { cabecerasMedidas, leerClientesExportados, leerTotalesExportados } from '../src/powerbi/exportacionPowerBi.ts';
import { probarVisual } from '../src/powerbi/pruebaVisual.ts';
import { configurarCopiaLocal, paginaCopia, prepararEnlaceCopia } from '../src/powerbi/copiaDiagnostico.ts';
import { eventosCambioVista, leerEstadoVista } from '../src/powerbi/estadoVista.ts';

test('el diagnóstico de la copia solo acepta enlaces privados de Power BI y no admite el informe original', () => {
  const copia = '6a5a36d5-a353-4da9-ab7d-2f55f1b3d5d9';
  const grupo = '2d5e9b18-a31a-4897-8048-715b29edc12c';
  const resultado = prepararEnlaceCopia(`https://app.powerbi.com/groups/${grupo}/reports/${copia}/${paginaCopia.id}?autoAuth=true`);
  assert.equal(resultado.id, copia);
  assert.equal(new URL(resultado.url).searchParams.get('groupId'), grupo);
  assert.equal(new URL(resultado.url).searchParams.has('autoAuth'), false);
  assert.equal(prepararEnlaceCopia(enlaceInforme), null);
  assert.equal(prepararEnlaceCopia(`https://app.powerbi.com/view?r=${copia}`), null);
  assert.equal(prepararEnlaceCopia(`https://otro.example/reportEmbed?reportId=${copia}`), null);
  assert.equal(prepararEnlaceCopia(`https://app.powerbi.com/reportEmbed?reportId=${copia}&ctid=${grupo}`), null);
});

test('la vista previa usa los dos visuales de la copia y solo funciona en desarrollo local', () => {
  const enlace = 'https://app.powerbi.com/reportEmbed?reportId=6a5a36d5-a353-4da9-ab7d-2f55f1b3d5d9';
  const cliente = '0e590ee5-637b-413f-ae14-8cf9b6fb50fd';
  const local = 'http://localhost:4000';
  const configuracion = configurarCopiaLocal(enlace, cliente, true, local);
  assert.equal(configuracion.informeId, new URL(enlace).searchParams.get('reportId'));
  assert.equal(configuracion.pagina, paginaCopia.id);
  assert.equal(configuracion.tituloPagina, paginaCopia.titulo);
  assert.deepEqual([configuracion.visual, configuracion.visualClientes], [paginaCopia.totales, paginaCopia.clientes]);
  assert.equal(configurarCopiaLocal(enlaceInforme, cliente, true, local), null);
  assert.equal(configurarCopiaLocal(enlace, undefined, true, local), null);
  assert.equal(configurarCopiaLocal(enlace, cliente, false, local), null);
  assert.equal(configurarCopiaLocal(enlace, cliente, true, 'https://preview.example'), null);
});

test('el diagnóstico solo consulta la tabla aprobada y no devuelve los datos', async () => {
  const tabla = { name: 'a64e675544059f2b910c', title: 'Detalle ventas por PM', type: 'tableEx' };
  const visuales = [{ ...tabla, type: 'card' }, { ...tabla, name: 'otra', title: 'Detalle ventas por Cliente' }, tabla];
  const llamadas = [];
  assert.equal(await probarVisual(visuales, async visual => {
    llamadas.push(visual.name);
    return 'PM,Ventas\r\nA,123 €';
  }), 'lectura');
  assert.deepEqual(llamadas, [tabla.name]);
  assert.equal(await probarVisual([tabla], async () => { throw new Error('SDK'); }), 'lectura-rechazada');
  assert.equal(await probarVisual([tabla], async () => 'PM,Ventas'), 'sin-filas');
  assert.equal(await probarVisual([tabla], async () => 'PM,Ventas\nA,123 €\nB,4 €'), 'varias-filas');
  assert.equal(await probarVisual([tabla, { ...tabla, name: 'otra' }], async () => {
    llamadas.push('inesperado');
    return '';
  }), 'visual-no-encontrado');
  assert.deepEqual(llamadas, [tabla.name]);
});

test('distingue formatos y no confunde Ventas E-1, valores ausentes ni encabezados duplicados', async () => {
  const tabla = { name: 'a64e675544059f2b910c', title: 'Detalle ventas por PM', type: 'tableEx' };
  assert.equal(await probarVisual([tabla], async () => 'PM,Uds,Ventas,Uds,%,%\nA,1,123 €,2,3,4'), 'lectura');
  assert.equal(await probarVisual([tabla], async () => 'PM;"Medidas[Ventas]";Uds;Uds\nA;123,45 €;1;2'), 'lectura');
  assert.equal(await probarVisual([tabla], async () => 'PM\t[ventas]\tUds\nA\t0\t1'), 'lectura');
  assert.equal(await probarVisual([tabla], async () => 'PM,Ventas E-1\nA,123 €'), 'ventas-no-identificada');
  assert.equal(await probarVisual([tabla], async () => 'PM,Ventas,[Ventas]\nA,123 €,22 €'), 'ventas-no-identificada');
  assert.equal(await probarVisual([tabla], async () => 'PM,Ventas\nA,'), 'ventas-sin-importe');
  assert.equal(await probarVisual([tabla], async () => 'PM,Ventas\nA,nota'), 'ventas-sin-importe');
  assert.equal(await probarVisual([tabla], async () => 'PM,Ventas\nA,"sin cierre'), 'csv-no-verificado');
});

const totales = {
  tipo: 'total', periodo: 'CurrentYTD FY', inicio_actual: '2026-05-01', corte_actual: '2026-11-25', inicio_anterior: '2025-05-01', corte_anterior: '2025-11-25',
  contexto: 'Ejercicio actual, PM: todos; Familia: todas', ventas_actual: '14300000', ventas_anterior: '15230000',
  mg_actual: '4900000', mg_anterior: '4300000', mgd_actual: '3800000', mgd_anterior: '3900000',
  pct_mg_actual: '3427', pct_mg_anterior: '2823', pct_mgd_actual: '2657', pct_mgd_anterior: '2561',
};
const cliente = (clave, elemento, ventas_actual, ventas_anterior) => ({ tipo: 'cliente', clave, elemento, ventas_actual, ventas_anterior });
const escapar = dato => `"${String(dato ?? '').replaceAll('"', '""')}"`;
const csv = (...filas) => `\ufeff${columnasResumen.join(',')}\r\n${filas.map(fila => columnasResumen.map(columna => escapar(fila[columna])).join(',')).join('\r\n')}`;

const totalesVisibles = {
  ventas_actual: '1.234,56 €', ventas_anterior: '2000 €', mg_actual: '-12,34 €', mg_anterior: '50 €',
  mgd_actual: '0 €', pct_mg_actual: '-1,0%', pct_mg_anterior: '2,5%', pct_mgd_actual: '0,0%',
};
const csvVisible = (columnas, filas) =>
  `${columnas.map(campo => cabecerasMedidas[campo] ?? campo).join(',')}\r\n${filas.map(fila => columnas.map(campo => escapar(fila[campo])).join(',')).join('\r\n')}`;

const csvDosTotales = (cambios = {}) => csvVisible([...Object.keys(cabecerasMedidas), 'Contexto Copilot'], [{
  ...totalesVisibles, 'Contexto Copilot': 'CurrentYTD FY|2026-05-01|2026-11-25|2025-05-01|2025-11-25', ...cambios,
}]);
const csvDosClientes = 'ClientePK,Nombre Cliente,Ventas,Ventas E-1\r\n001,"Cliente, S.L.",0 €,40 €';

test('la huella de la vista no cambia por un redibujado, pero sí si se cambia el período o el rango', async () => {
  let periodo = 'CurrentYTD FY';
  let corte = '2026-12-02';
  let redibujos = 0;
  const filtroPeriodo = { operator: 'In', target: { table: 'Periodos', column: 'Periodo' } };
  const visuales = [
    { name: 'totales', type: 'tableEx', getFilters: async () => [] },
    { name: 'clientes', type: 'tableEx', getFilters: async () => [{ operator: 'Top', itemCount: 5 }] },
    { name: 'periodo', type: 'slicer', getSlicerState: async () => ({ filters: [redibujos % 2
      ? { values: [periodo], ...filtroPeriodo } : { ...filtroPeriodo, values: [periodo] }] }) },
    { name: 'fechas', type: 'slicer', getSlicerState: async () => ({
      filters: [{ conditions: [{ operator: 'LessThanOrEqual', value: corte }] }],
    }) },
  ];
  const informe = {
    getFilters: async () => [],
    getActivePage: async () => ({
      name: 'piloto', getFilters: async () => [], getVisuals: async () => redibujos % 2 ? [...visuales].reverse() : visuales,
    }),
  };
  const leer = () => leerEstadoVista(informe, ['totales', 'clientes']);
  const fuente = {
    estadoVista: leer,
    paginaActiva: async () => ({
      nombre: 'piloto', titulo: 'Prueba Copilot',
      leerVisual: async nombre => { redibujos++; return nombre === 'totales' ? csvDosTotales() : csvDosClientes; },
    }),
  };
  assert.ok(!eventosCambioVista.includes('rendered'));
  const inicial = await leer();
  const captura = await capturarResumen(fuente, 'piloto', 'totales', () => true, 'clientes', 'Prueba Copilot');
  assert.equal(captura.estado, inicial);
  assert.equal(redibujos, 2);
  assert.equal(captura.resumen.impactos.length, 1);
  periodo = 'RollingMonth';
  assert.notEqual(await leer(), inicial);
  periodo = 'CurrentYTD FY';
  corte = '2026-11-30';
  assert.notEqual(await leer(), inicial);
});

test('rechaza la lectura si un segmentador o un visual autorizado no se puede comprobar', async () => {
  const visuales = [{ name: 'totales', type: 'tableEx', getFilters: async () => [] }];
  const informe = {
    getFilters: async () => [],
    getActivePage: async () => ({ name: 'piloto', getFilters: async () => [], getVisuals: async () => visuales }),
  };
  await assert.rejects(() => leerEstadoVista(informe, ['clientes']), /No se pudieron comprobar/);
  visuales.push({ name: 'periodo', type: 'slicer', getSlicerState: async () => { throw new Error('SDK'); } });
  await assert.rejects(() => leerEstadoVista(informe, ['totales']), /No se pudieron comprobar/);
});

test('dos visuales: exige contexto, preserva el total independiente y rechaza el ranking sin acotar', () => {
  const resumen = leerResumenDosVisuales(csvDosTotales(), csvDosClientes);
  assert.equal(resumen.indicadores[0].actual, 123456);
  assert.equal(resumen.indicadores[2].anterior, null);
  assert.equal(resumen.impactos[0].diferencia, -4000);
  assert.throws(() => leerResumenDosVisuales(csvDosTotales({ 'Contexto Copilot': 'CurrentYTD FY' }), csvDosClientes), /no devolvió/);
  const seis = csvDosClientes + Array.from({ length: 5 }, (_, id) => `\r\nx${id},Cliente,12 €,9 €`).join('');
  assert.throws(() => leerResumenDosVisuales(csvDosTotales(), seis), /no devolvió/);
});

const csvTramo = (contexto, cambios = {}) => csvDosTotales({ 'Contexto Copilot': contexto, ...cambios });

test('el contexto ampliado conserva la intersección real y no presupone la duración de cada período', () => {
  for (const [periodo, inicio, corte, inicioE1, finE1] of [
    ['CurrentYTD FY', '2026-11-23', '2026-11-27', '2025-11-23', '2025-11-27'],
    ['PreviousWeek', '2026-11-23', '2026-11-27', '2025-11-23', '2025-11-27'],
    ['RollingMonth -1', '2026-10-03', '2026-11-02', '2025-10-03', '2025-11-02'],
    ['Laboral Yesterday', '2026-12-01', '2026-12-01', '2025-12-01', '2025-12-01'],
    ['LastYTDPY', '2025-01-01', '2025-12-31', '2024-01-01', '2024-12-31'],
  ]) {
    const resumen = leerResumenDosVisuales(csvTramo(`v2|periodo|${periodo}|${inicio}|${corte}|${inicioE1}|${finE1}`), csvDosClientes);
    assert.equal(etiquetaPeriodo(resumen), periodo);
    assert.deepEqual([resumen.actual.inicio, resumen.actual.corte], [inicio, corte]);
    assert.deepEqual([resumen.anterior.inicio, resumen.anterior.corte], [inicioE1, finE1]);
    assert.equal(resumen.impactos.length, 1);
    assert.match(titularResumen(resumen), /Para las fechas efectivas/);
  }
});

test('fechas sin período: distingue rango personalizado, calendario sin período y selección no verificable', () => {
  const tramo = '2026-11-23|2026-11-27|2025-11-23|2025-11-27';
  const personalizado = leerResumenDosVisuales(csvTramo(`v2|fechas||${tramo}`), null);
  assert.equal(etiquetaPeriodo(personalizado), 'Rango personalizado');
  assert.equal(etiquetaPeriodo(leerResumenDosVisuales(csvTramo(`v2|sin-periodo||${tramo}`), null)), 'Sin período predefinido');
  assert.throws(() => leerResumenDosVisuales(csvTramo('v2|sin-fechas'), null), /No hay fechas/);
  assert.throws(() => leerResumenDosVisuales(csvTramo('v2|discontinuo'), null), /no forman un rango continuo/);
  assert.throws(() => leerResumenDosVisuales(csvTramo('v2|varios'), null), /más de un período/);
  for (const contexto of [`v2|fechas|Today|${tramo}`, `v2|periodo||${tramo}`, 'v2|fechas||2026-02-30|2026-03-01||']) {
    assert.throws(() => leerResumenDosVisuales(csvTramo(contexto), null), /no devolvió/);
  }
});

test('el contexto ampliado no oculta los totales si falta el comparable o si las ventas están en blanco', async () => {
  const solicitudes = [];
  for (const [contexto, cambios] of [
    ['v2|periodo|Today|2026-12-02|2026-12-02||', {}],
    ['v2|periodo|CurrentYTD FY|2026-11-23|2026-11-27|2025-11-24|2025-11-27', {}],
    ['v2|fechas||2026-11-23|2026-11-27|2025-11-23|2025-11-27', { ventas_actual: '' }],
  ]) {
    const fuente = {
      paginaActiva: async () => ({
        nombre: 'piloto', titulo: 'Prueba Copilot',
        leerVisual: async nombre => { solicitudes.push(nombre); return csvTramo(contexto, cambios); },
      }),
      estadoVista: async () => 'estable',
    };
    const { resumen } = await capturarResumen(fuente, 'piloto', 'totales', () => true, 'clientes', 'Prueba Copilot');
    assert.equal(resumen.indicadores[0].actual, cambios.ventas_actual === '' ? null : 123456);
    if (cambios.ventas_actual === '') {
      assert.match(titularResumen(resumen), /no devolvió un importe/);
    } else {
      assert.equal(resumen.anterior, null);
      assert.equal(resumen.indicadores[0].anterior, null);
    }
    assert.deepEqual(resumen.impactos, []);
  }
  assert.deepEqual(solicitudes, ['totales', 'totales', 'totales']);
  const cero = leerResumenDosVisuales(csvTramo('v2|periodo|Today|2026-12-02|2026-12-02||', { ventas_actual: '0 €' }), null);
  assert.equal(cero.indicadores[0].actual, 0);
});

test('el comparable acepta la extensión de febrero de Power BI sin inventar sus límites', () => {
  const extendido = leerResumenDosVisuales(csvTramo('v2|fechas||2025-02-27|2025-02-28|2024-02-27|2024-02-29'), null);
  assert.equal(extendido.anterior.corte, '2024-02-29');
  const distinto = leerResumenDosVisuales(csvTramo('v2|fechas||2025-02-28|2025-02-28|2024-02-28|2024-02-29'), null);
  assert.equal(distinto.anterior, null);
});

test('captura dos exportaciones acotadas en serie y descarta cambios entre lecturas', async () => {
  const simularDos = (estados, csvTotal = csvDosTotales()) => {
    const llamadas = [];
    const fuente = {
      paginaActiva: async () => ({
        nombre: 'p1', titulo: '05 Ventas Det.',
        leerVisual: async (id, limite) => { llamadas.push([id, limite]); return id === 'totales' ? csvTotal : csvDosClientes; },
      }),
      estadoVista: async () => estados.shift(),
    };
    return { llamadas, captura: () => capturarResumen(fuente, 'p1', 'totales', () => true, 'clientes') };
  };
  const estable = simularDos(['PM A', 'PM A', 'PM A']);
  assert.equal((await estable.captura()).resumen.impactos.length, 1);
  assert.deepEqual(estable.llamadas, [['totales', 2], ['clientes', 6]]);
  const cambia = simularDos(['PM A', 'PM B']);
  await assert.rejects(() => cambia.captura(), /Cambió la vista/);
  assert.deepEqual(cambia.llamadas, [['totales', 2]]);
  await assert.rejects(() => simularDos(['PM A', 'PM A', 'PM B']).captura(), /Cambió la vista/);
  const sinBase = simularDos(['PM A', 'PM A'], csvDosTotales({ ventas_anterior: '' }));
  assert.deepEqual((await sinBase.captura()).resumen.impactos, []);
  assert.deepEqual(sinBase.llamadas, [['totales', 2]]);
});

test('lee el CSV español de totales sin inferir período ni perder ceros', () => {
  const datos = csvVisible(Object.keys(cabecerasMedidas), [totalesVisibles]);
  const indicadores = leerTotalesExportados(datos);
  assert.deepEqual(indicadores.map(i => [i.actual, i.anterior]),
    [[123456, 200000], [-1234, 5000], [0, null], [-100, 250], [0, null]]);
  assert.throws(() => leerResumenVista(datos), /no devolvió/);
  assert.throws(() => leerTotalesExportados(datos.replace('1.234,56 €', '1,234.56 €')), /no devolvió/);
});

test('lee nombres y ordena solo clientes comparables sin confundir los vacíos con cero', () => {
  const datos = 'ClientePK,Nombre Cliente,Ventas,Ventas E-1\r\n' +
    '0001,"Cliente, S.L.",0 €,500 €\r\n22,Cliente B,,99999 €\r\n33,Cliente C,10000 €,9950 €\r\n44,Cliente D,-600 €,0 €';
  const resultado = leerClientesExportados(datos);
  assert.equal(resultado.totalClientes, 4);
  assert.equal(resultado.sinComparacion, 1);
  assert.deepEqual(resultado.impactosComparables.map(i => [i.clave, i.nombre, i.diferencia]),
    [['44', 'Cliente D', -60000], ['0001', 'Cliente, S.L.', -50000], ['33', 'Cliente C', 5000]]);
  assert.throws(() => leerClientesExportados(datos + '\r\n0001,Otro,0 €,0 €'), /no coincide/);
});

test('el resumen en vivo admite encabezados visibles solo si incluye el contrato de contexto', () => {
  const columnas = columnasResumen.filter(campo => !['mgd_anterior', 'pct_mgd_anterior'].includes(campo));
  const total = { ...totales, ...totalesVisibles };
  const fila = cliente('01', 'Cliente de prueba', '0 €', '40 €');
  const resumen = leerResumenVista(csvVisible(columnas, [total, fila]));
  assert.equal(resumen.indicadores[0].actual, 123456);
  assert.equal(resumen.indicadores[2].anterior, null);
  assert.equal(resumen.impactos[0].diferencia, -4000);
  assert.throws(() => leerResumenVista(csvVisible(columnas, [total, { ...fila, ventas_actual: '150' }])), /no devolvió/);
  assert.throws(() => leerResumenVista(csvVisible(columnas, [{ ...total, contexto: '' }])), /no devolvió/);
});

test('acumulado: conserva totales de Power BI y ordena clientes por impacto absoluto, no por ventas', () => {
  const resumen = leerResumenVista(csv(totales,
    cliente('a', 'Empresa "A", S.A.', 4480000, 4260000), cliente('b', 'Empresa B', 0, 1400000),
    cliente('c', 'Empresa C', 450000, 0), cliente('d', 'Empresa D', 48000000, 48000000),
  ) + '\r\n\r\n"Filtros aplicados:\nPeríodo fiscal = FY 2026"');
  assert.equal(resumen.actual.ejercicio, 'FY2026');
  assert.equal(resumen.anterior.ejercicio, 'FY2025');
  assert.equal(resumen.indicadores[0].actual, 14300000);
  assert.deepEqual(resumen.impactos.map(item => item.clave), ['b', 'c', 'a']);
  assert.equal(resumen.impactos[2].nombre, 'Empresa "A", S.A.');
  assert.match(titularResumen(resumen), /bajan 9300\s€.*margen bruto mejora/);
  assert.equal(variacion(resumen.indicadores[3]).etiqueta, '+6,04 p. p.');
  assert.equal(formatoValor(14300013, 'eur').replace(/\s/g, ' '), '143.000 €');
});

test('filtro PM: no inventa un porcentaje cuando la base de comparación es cero', () => {
  const resumen = leerResumenVista(csv({ ...totales, contexto: 'PM: Norte', ventas_anterior: '0' }));
  const cambio = variacion(resumen.indicadores[0]);
  assert.equal(resumen.contexto, 'PM: Norte');
  assert.equal(cambio.diferencia, 14300000);
  assert.equal(cambio.relativa, null);
  assert.doesNotMatch(titularResumen(resumen), /tasa de margen/);
});

test('desglosa los impactos positivos y negativos sin atribuirles toda la variación de ventas', () => {
  const resumen = leerResumenVista(csv(totales,
    cliente('a', 'Cliente A', 100, 4_000), cliente('b', 'Cliente B', 6_000, 1_000), cliente('c', 'Cliente C', 0, 7_000),
  ));
  const { subidas, caidas, total, saldo, resto } = desgloseImpactos(resumen);
  assert.deepEqual(subidas.map(fila => fila.clave), ['b']);
  assert.deepEqual(caidas.map(fila => fila.clave), ['c', 'a']);
  assert.equal(total, -930_000);
  assert.equal(saldo, -5_900);
  assert.equal(resto, -924_100);
  assert.equal(saldo + resto, total);
  assert.equal(desgloseImpactos(leerResumenVista(csv(totales))), null);
  assert.match(titularResumen(resumen), /margen bruto mejora en .*tasa de margen varía \+6,04 p\. p\./);
});

test('el saldo del ranking puede tener sentido opuesto a la variación neta del informe', () => {
  const resumen = leerResumenVista(csv({ ...totales, ventas_actual: '15530000' },
    cliente('a', 'Cliente A', 0, 750_000), cliente('b', 'Cliente B', 250_000, 0),
  ));
  const { total, saldo, resto } = desgloseImpactos(resumen);
  assert.deepEqual([total, saldo, resto], [300_000, -500_000, 800_000]);
});

test('MGD reciente: conserva el valor actual y deja comparación y porcentaje anterior como no disponibles', () => {
  const resumen = leerResumenVista(csv({ ...totales, mgd_anterior: '', pct_mgd_anterior: '' }));
  assert.equal(resumen.indicadores[2].actual, 3800000);
  assert.equal(resumen.indicadores[2].anterior, null);
  assert.equal(variacion(resumen.indicadores[2]).etiqueta, 'N/D');
  assert.equal(resumen.indicadores[4].anterior, null);
  assert.equal(variacion(resumen.indicadores[4]).etiqueta, 'N/D');
  assert.notEqual(resumen.indicadores[0].anterior, null);
});

test('filtro Familia: muestra N/D y suprime los impactos sin comparativo', () => {
  const sinComparar = { ...totales, contexto: 'Familia: Monitores', inicio_anterior: '', corte_anterior: '' };
  for (const campo of columnasResumen.filter(columna => columna.endsWith('_anterior'))) sinComparar[campo] = '';
  const resumen = leerResumenVista(csv(sinComparar));
  assert.equal(resumen.anterior, null);
  assert.equal(variacion(resumen.indicadores[0]).etiqueta, 'N/D');
  assert.match(titularResumen(resumen), /No hay un dato comparable/);
  assert.throws(() => leerResumenVista(csv(sinComparar, cliente('a', 'A', 1, 0))), /no devolvió/);
});

test('acepta equivalencia del 29 de febrero al último día del mes anterior', () => {
  const resumen = leerResumenVista(csv({ ...totales, inicio_actual: '2027-05-01', corte_actual: '2028-02-29', inicio_anterior: '2026-05-01', corte_anterior: '2027-02-28' }));
  assert.equal(resumen.actual.ejercicio, 'FY2027');
});

test('distingue el ejercicio completo de una ventana móvil que cruza años fiscales', () => {
  const completo = leerResumenVista(csv({ ...totales, periodo: 'Current FY', corte_actual: '2027-04-30', corte_anterior: '2026-04-30' }));
  assert.equal(etiquetaPeriodo(completo), 'Current FY');
  const movil = leerResumenVista(csv({ ...totales, periodo: 'RollingMonth', inicio_actual: '2026-04-15', corte_actual: '2026-05-14', inicio_anterior: '2025-04-15', corte_anterior: '2025-05-14' }));
  assert.equal(movil.actual.ejercicio, 'FY2025–FY2026');
  assert.match(titularResumen(movil), /fechas efectivas/);
  assert.throws(() => leerResumenVista(csv({ ...totales, periodo: 'Current FY' })), /no devolvió/);
  assert.throws(() => leerResumenVista(csv({ ...totales, periodo: 'otro' })), /no devolvió/);
});

test('rechaza períodos desalineados, fechas imposibles, fuentes no verificables y clientes duplicados', () => {
  for (const cambio of [
    { corte_anterior: '2025-11-24' }, { corte_actual: '2026-06-31' }, { inicio_actual: '2026-01-01' },
    { contexto: '' }, { mg_actual: '1.234,56' }, { ventas_actual: '' }, { inicio_anterior: '' },
  ]) assert.throws(() => leerResumenVista(csv({ ...totales, ...cambio })), /no devolvió/);
  assert.throws(() => leerResumenVista(csv(totales, totales)), /no devolvió/);
  assert.throws(() => leerResumenVista(csv(totales, cliente('a', 'A', 1, 2), cliente('a', 'B', 1, 2))), /no devolvió/);
  assert.throws(() => leerResumenVista(csv(totales, ...Array.from({ length: 6 }, (_, id) => cliente(String(id), 'A', 1, 2)))), /no devolvió/);
  assert.throws(() => leerResumenVista(csv(totales).replace('mgd_actual', 'mg_actual')), /no devolvió/);
});

function simular({ pagina = 'p1', visual = 'v1', estados = ['estable', 'estable'] } = {}) {
  return {
    paginaActiva: async () => ({ nombre: pagina, titulo: '05 Ventas Det.', leerVisual: async nombre => nombre === visual ? csv(totales) : null }),
    estadoVista: async () => estados.shift(),
  };
}

test('lee solo la página y el visual autorizados, y descarta capturas obsoletas', async () => {
  const captura = await capturarResumen(simular(), 'p1', 'v1', () => true);
  assert.equal(captura.titulo, '05 Ventas Det.');
  await assert.rejects(() => capturarResumen(simular({ pagina: 'p2' }), 'p1', 'v1', () => true), /Abre/);
  await assert.rejects(() => capturarResumen(simular({ visual: 'v2' }), 'p1', 'v1', () => true), /visual autorizado/);
  await assert.rejects(() => capturarResumen(simular({ estados: ['PM A', 'PM B'] }), 'p1', 'v1', () => true), /Cambió la vista/);
  await assert.rejects(() => capturarResumen(simular({ estados: [undefined] }), 'p1', 'v1', () => true), /verificar el estado/);
  await assert.rejects(() => capturarResumen(simular(), 'p1', 'v1', () => false), /verificar el estado/);
});

test('el piloto es optativo, exige la empresa configurada y solo acepta el informe privado aprobado', () => {
  const entorno = {
    VITE_POWERBI_PILOTO_ACTIVO: 'true', VITE_POWERBI_PILOTO_EMPRESA: '1',
    VITE_POWERBI_PILOTO_CLIENTE: '6a5a36d5-a353-4da9-ab7d-2f55f1b3d5d9',
    VITE_POWERBI_PILOTO_PAGINA: 'p1', VITE_POWERBI_PILOTO_VISUAL: 'v1', VITE_POWERBI_PILOTO_ENLACE: enlaceInforme,
  };
  assert.equal(configurarPiloto(undefined, entorno), null);
  assert.equal(configurarPiloto(2, entorno), null);
  assert.equal(configurarPiloto(1, {}), null);
  assert.equal(configurarPiloto(1, { ...entorno, VITE_POWERBI_PILOTO_VISUAL_CLIENTES: 'v1' }), null);
  assert.equal(configurarPiloto(1, { ...entorno, VITE_POWERBI_PILOTO_VISUAL_CLIENTES: 'v2' }).visualClientes, 'v2');
  assert.equal(configurarPiloto(1, { ...entorno, VITE_POWERBI_PILOTO_ENLACE: `https://otro.example/reportEmbed?reportId=${idInforme}` }), null);
  assert.equal(configurarPiloto(1, { ...entorno, VITE_POWERBI_PILOTO_ENLACE: enlaceInforme.replace(idInforme, 'otro') }), null);
  const url = new URL(configurarPiloto(1, entorno).enlace);
  assert.equal(url.searchParams.get('reportId'), idInforme);
  assert.equal(url.searchParams.has('autoAuth'), false);
});
