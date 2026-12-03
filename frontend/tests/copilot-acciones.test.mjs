import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import test from 'node:test';
import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import ts from 'typescript';

const cargar = (nombre, requerir = createRequire(import.meta.url)) => {
  const archivo = new URL(`../src/components/copilot/${nombre}`, import.meta.url);
  const javascript = ts.transpileModule(readFileSync(archivo, 'utf8'), {
    compilerOptions: { jsx: ts.JsxEmit.ReactJSX, module: ts.ModuleKind.CommonJS },
  }).outputText;
  const modulo = {};
  new Function('exports', 'require', javascript)(modulo, requerir);
  return modulo;
};
const util = cargar('copilotUi.ts');
const require = createRequire(import.meta.url);
const { MenuFilaCopilot, OpcionesCopilot } = cargar('CopilotAcciones.tsx', id => id === './copilotUi' ? util : require(id));
const { alPulsarEscape, filasDeGrafico, turnoParaAccion } = util;
const fila = {
  nombre: 'Portátiles',
  grafico: 'Portátiles',
  opciones: [
    { id: 'fila.1.0.detalle.sku', etiqueta: 'Ver detalle por SKU' },
    { id: null, etiqueta: '¿Por qué ha cambiado?', motivo: 'No hay un puente compatible.' },
  ],
};

test('El menú de fila ofrece controles nativos, etiquetas y motivo de una acción no disponible', () => {
  const html = renderToStaticMarkup(React.createElement(MenuFilaCopilot, { fila, elegir() {} }));
  assert.match(html, /<button[^>]+type="button"[^>]+aria-expanded="false"[^>]+aria-label="Acciones de Portátiles"/);
  assert.match(html, /<button[^>]+type="button"[^>]*>Ver detalle por SKU/);
  assert.match(html, /<button[^>]+disabled=""[^>]*>¿Por qué ha cambiado\?/);
  assert.match(html, /No hay un puente compatible/);
});

test('La selección envía solo la clave de la acción y su respuesta de origen', () => {
  const recibidos = [];
  const opciones = OpcionesCopilot({ fila, elegir: accion => recibidos.push(turnoParaAccion(19, accion)) });
  const botones = opciones.props.children.map(li => li.props.children);
  botones[0].props.onClick();
  assert.deepEqual(recibidos, [{ accion_message_id: 19, accion_id: 'fila.1.0.detalle.sku' }]);
  assert.equal(turnoParaAccion(19, fila.opciones[1]), null);
  assert.equal(turnoParaAccion(Number.NaN, fila.opciones[0]), null);
});

test('Una barra ambigua o sin fila firmada no activa acciones', () => {
  const interaccion = { filas: { familia: { 0: fila }, seccion: { 5: { ...fila, grafico: 'Redes' } } } };
  assert.deepEqual(filasDeGrafico(interaccion, ['Portátiles', 'No verificada']).map(([e]) => e), ['Portátiles']);
  interaccion.filas.seccion[8] = fila;
  assert.deepEqual(filasDeGrafico(interaccion, ['Portátiles', 'Redes']).map(([e]) => e), ['Redes']);
});

test('Escape cierra las acciones de fila, sin interceptar otras teclas', () => {
  let cierres = 0;
  const cerrar = () => cierres++;
  alPulsarEscape({ key: 'Enter' }, cerrar);
  assert.equal(cierres, 0);
  alPulsarEscape({ key: 'Escape' }, cerrar);
  assert.equal(cierres, 1);
  const codigo = readFileSync(new URL('../src/components/copilot/CopilotAcciones.tsx', import.meta.url), 'utf8');
  assert.match(codigo, /setAbierto\(false\);\s*disparador\.current\?\.focus\(\)/);
});

test('La fila no captura el clic y las animaciones de progreso respetan movimiento reducido', () => {
  const filas = readFileSync(new URL('../src/components/copilot/CopilotResult.tsx', import.meta.url), 'utf8');
  const pagina = readFileSync(new URL('../src/pages/AiCopilot.tsx', import.meta.url), 'utf8');
  assert.doesNotMatch(filas, /<tr[^>]*\sonClick=/);
  assert.doesNotMatch(pagina, /(?<!motion-safe:)\banimate-(?:spin|in|pulse)\b/);
});
