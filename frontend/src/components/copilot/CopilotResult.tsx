import { useState } from 'react';
import type { CopilotCell, CopilotResultBlock, CopilotResultView } from '../../services/api';

const units: Record<string, string> = { eur: '€', porcentaje: '%', pp: 'p. p.', dias: 'días', unidades: 'unidades' };
const labels = { calculado: 'Calculado', sin_datos: 'Sin datos', error: 'No se pudo calcular', no_disponible: 'No disponible' };
const ROWS_PER_PAGE = 20;
const numberFormat = new Intl.NumberFormat('es-ES', { maximumFractionDigits: 0, useGrouping: 'always' });
const decimalFormat = new Intl.NumberFormat('es-ES', { minimumFractionDigits: 2, maximumFractionDigits: 2, useGrouping: 'always' });

function formatCell(value: CopilotCell, unit: string): string {
  if (value === null || value === undefined) return 'N/D';
  if (typeof value === 'boolean') return value ? 'Sí' : 'No';
  if (typeof value !== 'number') return value;
  const formatted = (['eur', 'unidades'].includes(unit) ? numberFormat : decimalFormat).format(value);
  return unit === 'unidades' ? formatted : `${formatted}${units[unit] ? ` ${units[unit]}` : ''}`;
}

export function CopilotResultCards({ result }: { result: CopilotResultView }) {
  if (!result.tarjetas?.length) return null;
  return (
    <div className="mb-5 grid grid-cols-1 gap-2 min-[360px]:grid-cols-2 sm:gap-3 xl:grid-cols-3" aria-label="Indicadores del resumen">
      {result.tarjetas.map(({ clave, etiqueta, unidad, valor }) => (
        <div key={clave} className="min-w-0 rounded-xl border border-slate-200 bg-white p-3 sm:p-4 dark:border-slate-700 dark:bg-slate-900/50">
          <p className="text-xs font-medium text-slate-600 dark:text-slate-300">{etiqueta}</p>
          <p className={`mt-2 text-base font-semibold tabular-nums [overflow-wrap:anywhere] sm:text-xl ${valor !== null && clave.includes('variacion') ? (valor < 0 ? 'text-red-700 dark:text-red-300' : 'text-emerald-700 dark:text-emerald-300') : ''}`}>
            {valor === null ? 'No disponible' : formatCell(valor, unidad)}
          </p>
          {valor === null && clave === 'variacion_ventas_pct' && result.periodo_anterior && <p className="mt-1 text-xs text-slate-600 dark:text-slate-400">Sin una base comparable verificada</p>}
        </div>
      ))}
    </div>
  );
}

export function CopilotResultMeta({ result }: { result: CopilotResultView }) {
  return (
    <div className="mb-4 rounded-xl border border-slate-200 bg-slate-50 p-3 text-xs leading-5 text-slate-700 sm:p-4 dark:border-slate-700 dark:bg-slate-900/50 dark:text-slate-300">
      <div className="mb-2 flex flex-wrap items-center gap-x-3 gap-y-1">
        <span className="rounded-full bg-blue-100 px-2 py-0.5 font-semibold text-blue-800 dark:bg-brand-cyan/10 dark:text-brand-cyan">Resultado guardado</span>
        <strong>{result.metrica}{units[result.unidad] ? ` · ${units[result.unidad]}` : ''}</strong>
      </div>
      <dl className="grid gap-1 sm:grid-cols-2">
        <div><dt className="inline font-semibold">Período analizado: </dt><dd className="inline">{result.periodo_actual?.etiqueta ?? 'Sin ventana fechada'}</dd></div>
        {result.periodo_anterior && <div><dt className="inline font-semibold">Frente a: </dt><dd className="inline">{result.periodo_anterior.etiqueta}</dd></div>}
        <div><dt className="inline font-semibold">Último dato observado: </dt><dd className="inline">{result.ultimo_dato?.split('-').reverse().join('/') || 'No disponible'}</dd></div>
        {result.filtros.length > 0 && <div><dt className="inline font-semibold">Filtros: </dt><dd className="inline">{result.filtros.map(filter => `${filter.nombre}: ${formatCell(filter.valor, 'texto')}`).join(' · ')}</dd></div>}
      </dl>
      {result.aviso && <p className="mt-2 border-t border-slate-200 pt-2 dark:border-slate-700">{result.aviso}</p>}
    </div>
  );
}

function ResultBlock({ block }: { block: CopilotResultBlock }) {
  const [page, setPage] = useState(0);
  const start = page * ROWS_PER_PAGE;
  const shown = block.filas.slice(start, start + ROWS_PER_PAGE);
  return (
    <section className="min-w-0 rounded-xl border border-slate-200 p-3 sm:p-4 dark:border-slate-700" aria-label={block.titulo}>
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h3 className="text-sm font-semibold">{block.titulo}</h3>
        <span className={`text-xs ${block.estado === 'error' ? 'text-red-700 dark:text-red-300' : 'text-slate-600 dark:text-slate-400'}`}>{labels[block.estado]}</span>
      </div>
      {block.periodo_actual && <p className="mt-1 text-xs text-slate-600 dark:text-slate-400">{block.periodo_actual.etiqueta}{block.periodo_anterior && ` frente a ${block.periodo_anterior.etiqueta}`}</p>}
      {block.detalle && block.detalle !== labels[block.estado] && <p className="mt-1 text-xs text-slate-600 dark:text-slate-400">{block.detalle}</p>}
      {shown.length > 0 && block.columnas.length > 0 && (
        // The table can be scrolled horizontally with the keyboard on narrow screens.
        // eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex
        <div className="copilot-table-scroll mt-2! mb-1!" role="region" aria-label={`Tabla: ${block.titulo}`} tabIndex={0}>
          <table className="w-full text-left text-[13px]">
            <thead className="bg-slate-100 dark:bg-slate-900">
              <tr>{block.columnas.map(col => <th scope="col" className="min-w-24 px-3 py-2" key={col.clave}>{col.etiqueta}</th>)}</tr>
            </thead>
            <tbody>{shown.map((row, i) => (
              <tr key={start + i} className="border-t border-slate-200 dark:border-slate-700">
                {block.columnas.map((col, j) => <td className={`px-3 py-2 ${col.unidad !== 'texto' ? 'whitespace-nowrap text-right tabular-nums' : 'min-w-28'}`} key={col.clave}>{formatCell(row[j], col.unidad)}</td>)}
              </tr>
            ))}</tbody>
          </table>
        </div>
      )}
      {block.filas.length > ROWS_PER_PAGE && (
        <div className="mt-2 flex flex-wrap items-center justify-end gap-2 text-xs">
          <span aria-live="polite">{start + 1}–{start + shown.length} de {block.filas.length} filas guardadas</span>
          <button type="button" disabled={page === 0} onClick={() => setPage(value => value - 1)} className="min-h-9 rounded border border-slate-300 px-2 disabled:opacity-40 dark:border-slate-600">Anterior</button>
          <button type="button" disabled={start + shown.length >= block.filas.length} onClick={() => setPage(value => value + 1)} className="min-h-9 rounded border border-slate-300 px-2 disabled:opacity-40 dark:border-slate-600">Siguiente</button>
        </div>
      )}
      {block.limitado && <p className="mt-2 text-xs text-slate-600 dark:text-slate-400">La consulta alcanzó el límite de filas guardadas.</p>}
    </section>
  );
}

export function CopilotResultTables({ result }: { result: CopilotResultView }) {
  return <div className="space-y-3">{result.bloques.map(block => <ResultBlock key={block.clave} block={block} />)}</div>;
}
