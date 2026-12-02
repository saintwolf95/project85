import { ArrowDown, ArrowUp, X } from 'lucide-react';
import { desgloseImpactos, etiquetaPeriodo, fechaCorta, formatoValor, titularResumen, variacion } from './resumenVista';
import type { Impacto, Periodo, ResumenVista } from './resumenVista';

type Captura = { resumen: ResumenVista; titulo: string; fecha: Date };
const fechas = ({ inicio, corte }: Periodo) => inicio === corte ? fechaCorta(inicio) : `${fechaCorta(inicio)}–${fechaCorta(corte)}`;
const cambioVentas = (actual: number, anterior = 0) => variacion({ etiqueta: 'Ventas', unidad: 'eur', actual, anterior });

function Cambio({ diferencia, etiqueta }: { diferencia: number | null; etiqueta: string }) {
  const estilo = diferencia === null || diferencia === 0 ? 'text-slate-500 dark:text-slate-400' :
    diferencia > 0 ? 'text-emerald-700 dark:text-emerald-300' : 'text-red-700 dark:text-red-300';
  return (
    <span className={`inline-flex items-center gap-1 font-semibold ${estilo}`}>
      {diferencia !== null && diferencia > 0 && <ArrowUp aria-hidden="true" size={14} />}
      {diferencia !== null && diferencia < 0 && <ArrowDown aria-hidden="true" size={14} />}
      {etiqueta}
    </span>
  );
}

function GrupoClientes({ titulo, clientes }: { titulo: string; clientes: Impacto[] }) {
  if (!clientes.length) return null;
  return (
    <div>
      <h4 className="text-sm font-medium">{titulo}</h4>
      <ol className="divide-y divide-slate-200 dark:divide-slate-700">
        {clientes.map(cliente => (
          <li key={cliente.clave} className="grid grid-cols-[minmax(0,1fr)_auto] gap-1 py-2 text-sm">
            <span className="break-words font-medium">{cliente.nombre}</span>
            <Cambio {...cambioVentas(cliente.actual, cliente.anterior)} />
            <span className="col-span-2 text-xs text-slate-600 dark:text-slate-400">Tramo actual: {formatoValor(cliente.actual, 'eur')} · E-1: {formatoValor(cliente.anterior, 'eur')}</span>
          </li>
        ))}
      </ol>
    </div>
  );
}

export function PanelResumenVista({ captura, leyendo, aviso, cerrar }: {
  captura: Captura | null; leyendo: boolean; aviso: string; cerrar: () => void;
}) {
  const resumen = captura?.resumen;
  const desglose = resumen && desgloseImpactos(resumen);
  return (
    <aside id="powerbi-resumen-vista" aria-labelledby="powerbi-resumen-titulo" className="space-y-4 overflow-auto rounded-xl border border-slate-200 bg-white p-4 xl:h-full dark:border-slate-700 dark:bg-slate-900">
      <header className="flex items-start justify-between gap-3">
        <div>
          <p className="text-xs font-medium text-slate-500 dark:text-slate-400">Power BI · Período seleccionado</p>
          <h2 id="powerbi-resumen-titulo" className="mt-1 text-lg font-semibold">Resumen de esta vista</h2>
        </div>
        <button type="button" onClick={cerrar} aria-label="Cerrar resumen" className="rounded-md p-2 hover:bg-slate-100 focus-visible:ring-2 dark:hover:bg-slate-800">
          <X aria-hidden="true" size={18} />
        </button>
      </header>
      {leyendo && <p role="status" className="text-sm">Verificando la vista y leyendo sus totales…</p>}
      {aviso && <p role="status" className="rounded-lg bg-slate-100 p-3 text-sm text-slate-700 dark:bg-slate-800 dark:text-slate-200">{aviso}</p>}
      {resumen && captura && (
        <div className="space-y-4">
          <div className="space-y-1 break-words rounded-lg bg-slate-100 p-3 text-xs leading-5 text-slate-700 dark:bg-slate-800 dark:text-slate-200">
            <p><strong>Página:</strong> {captura.titulo}</p>
            <p><strong>Período:</strong> {etiquetaPeriodo(resumen)}</p>
            <p><strong>Fechas efectivas:</strong> {fechas(resumen.actual)}</p>
            <p>{resumen.anterior ? <><strong>Tramo E-1:</strong> {fechas(resumen.anterior)}</> : 'Sin tramo comparable confirmado.'}</p>
            <p><strong>Contexto informado por Power BI:</strong> {resumen.contexto}</p>
          </div>
          <p className="text-sm leading-6">{titularResumen(resumen)}</p>
          <dl className="divide-y divide-slate-200 rounded-lg border border-slate-200 dark:divide-slate-700 dark:border-slate-700">
            {resumen.indicadores.map(indicador => {
              const cambio = variacion(indicador);
              return (
                <div key={indicador.etiqueta} className="grid grid-cols-2 gap-2 p-3 text-sm">
                  <dt className="font-medium">{indicador.etiqueta}</dt>
                  <dd className="break-words text-right font-semibold">{formatoValor(indicador.actual, indicador.unidad)}</dd>
                  <dd className="text-xs text-slate-600 dark:text-slate-400">{resumen.anterior?.ejercicio ?? 'Comparable'}: {formatoValor(indicador.anterior, indicador.unidad)}</dd>
                  <dd className="break-words text-right text-xs">
                    <span className="sr-only">Diferencia: </span><Cambio {...cambio} />{cambio.relativa && <span className="block text-slate-600 dark:text-slate-400">{cambio.relativa}</span>}
                  </dd>
                </div>
              );
            })}
          </dl>
          <section aria-labelledby="powerbi-impactos-titulo" className="space-y-2">
            <h3 id="powerbi-impactos-titulo" className="font-semibold">Clientes con mayor impacto</h3>
            {desglose ? (
              <>
                <dl className="space-y-1 rounded-lg bg-slate-100 p-3 text-xs dark:bg-slate-800">
                  {([
                    ['Variación total de ventas', desglose.total],
                    ['Saldo de los clientes mostrados', desglose.saldo],
                    ['Resto no desglosado', desglose.resto],
                  ] as const).map(([etiqueta, importe]) => (
                    <div className="flex items-start justify-between gap-2" key={etiqueta}>
                      <dt>{etiqueta}</dt>
                      <dd className="text-right"><Cambio {...cambioVentas(importe)} /></dd>
                    </div>
                  ))}
                </dl>
                <p className="text-xs text-slate-600 dark:text-slate-400">El resto es la diferencia entre el total del informe y el saldo mostrado; puede incluir ventas sin cliente o sin comparable. No identifica causas.</p>
                <GrupoClientes titulo="Mayores caídas dentro del ranking" clientes={desglose.caidas} />
                <GrupoClientes titulo="Mayores subidas dentro del ranking" clientes={desglose.subidas} />
              </>
            ) : <p className="text-sm text-slate-600 dark:text-slate-400">El visual no devolvió cambios por cliente verificables en esta vista.</p>}
          </section>
          <p className="text-xs leading-5 text-slate-600 dark:text-slate-400">Las fechas indican el período seleccionado, no acreditan la fecha de la última venta ni que la carga esté completa. Lectura de Power BI: <time dateTime={captura.fecha.toISOString()}>{captura.fecha.toLocaleString('es-ES')}</time>. N/D significa que el visual no entregó un valor utilizable.</p>
        </div>
      )}
    </aside>
  );
}
