import { useState, useRef, useEffect, useLayoutEffect, useCallback, useSyncExternalStore } from 'react';
import { useAccess } from '../context/useAccess';
import { enviarCopilot, guardarOpinionCopilot, registrarContratoErroneo, registrarPrimeraTarjeta } from '../services/api';
import type { CopilotClarification, CopilotExecution, CopilotOpinion, CopilotProfile, CopilotStreamEvent } from '../services/api';
import { api, getCopilotChats, getCopilotChatHistory, deleteCopilotChat, renameCopilotChat, getBusinessContext, updateBusinessContext, uploadBusinessDocument, getLibreriaDocuments, getCopilotCapabilities } from '../services/api';
import type { CopilotCapabilities, CopilotChat, CopilotMessage, CopilotPendingTurn, CopilotResultView, LibreriaDocument } from '../services/api';
import { CopilotFiscalCards, CopilotFiscalIntro, CopilotResultCards, CopilotResultMeta, CopilotResultTables } from '../components/copilot/CopilotResult';
import { OpcionesCopilot } from '../components/copilot/CopilotAcciones';
import { alPulsarEscape, filasDeGrafico, relojEnvio, suscribirPreferencias, turnoParaAccion } from '../components/copilot/copilotUi';
import { listarCopilotVistas, fijarCopilotVista, quitarCopilotVista, abrirCopilotBriefing, cambiarCopilotBriefing } from '../services/api';
import type { CopilotAccion, CopilotBriefing, CopilotTurnoVisual, CopilotVistaFijada } from '../services/api';
import { Send, Bot, User, Zap, Brain, Plus, MessageSquare, Trash2, Pencil, Loader2, Menu, X, BookOpen, Save, Paperclip, Download, Copy, Check, Library, ChevronDown, RotateCcw, AlertCircle, ArrowRight, FileText } from 'lucide-react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import rehypeSanitize from 'rehype-sanitize';
import { BarChart, Bar, LineChart, Line, PieChart, Pie, XAxis, YAxis, Tooltip, ResponsiveContainer, Cell, CartesianGrid, Legend } from 'recharts';

const COLORS = ['#0071e3', '#5ac8fa', '#a7c7ed', '#c7ddf4', '#86868b'];
const MAX_SELECTED_LIB_DOCS = 10;

const SALES_SUGGESTIONS = [
  { label: 'Ventas año fiscal', prompt: '¿Cuáles son las ventas acumuladas del año fiscal?' },
  { label: 'Cómo va la empresa', prompt: '¿Cómo va la empresa?' },
  { label: 'Caídas del mes', prompt: 'Compara las ventas de este mes con el mes anterior y muestra los 5 SKU que más explican la caída' },
  { label: 'Margen y MGD', prompt: 'Compara ventas, margen y MGD de este mes con el mes anterior por familia' },
  { label: 'Productos A en caída', prompt: 'Identifica los productos clase A que más han caído en los últimos 30 días' },
  { label: 'Ventas por PM', prompt: 'Compara las ventas del año fiscal por Product Manager' },
];

const INVENTORY_SUGGESTIONS = [
  { label: 'Riesgo de rotura', prompt: '¿Qué productos tienen riesgo de rotura de stock inmediato?' },
  { label: 'Inventario por familia', prompt: 'Dame un resumen del inventario agrupado por familia de producto' },
  { label: 'Artículos AZ críticos', prompt: 'Muéstrame los artículos AZ con más ventas y menos inventario disponible' },
  { label: 'Capital clase C', prompt: '¿Cuánto inventario en euros tenemos en productos clase C?' },
  { label: 'Días cobertura A', prompt: 'Listado de productos clase A con menos de 15 días de cobertura' },
];

const METRICS_MARKER_PATTERN = /<!-- copilot_metrics: ([A-Za-z0-9+/=]+) -->/;
const CHART_MARKER_PATTERN = /<!-- copilot_chart: ([A-Za-z0-9+/=]+) -->/;
const FOLLOWUPS_MARKER_PATTERN = /<!-- copilot_followups: ([A-Za-z0-9+/=]+) -->/;
const REPORT_MARKER_PATTERN = /<!-- copilot_report: [A-Za-z0-9+/=]+\.[a-f0-9]{64} -->/;
const PRESENTATION_MARKERS = /<!-- (?:sql_export|copilot_metrics|copilot_chart|copilot_visual_signature|copilot_followups|copilot_report): [\s\S]*? -->/g;
const decodeBase64Utf8 = (encoded: string) => {
  try {
    const bytes = Uint8Array.from(atob(encoded), character => character.charCodeAt(0));
    return new TextDecoder('utf-8', { fatal: true }).decode(bytes);
  } catch {
    return null;
  }
};
const cleanCopilotContent = (content: string) => content.replace(PRESENTATION_MARKERS, '').trim();
const hasCopilotExport = (content: string) => /<!-- sql_export: [\s\S]*? -->/.test(content);
const hasCopilotReport = (content: string) => REPORT_MARKER_PATTERN.test(content);
const hasAnalyticalLayout = (content: string) => hasCopilotReport(content)
  || METRICS_MARKER_PATTERN.test(content) || CHART_MARKER_PATTERN.test(content);

type CopilotMetricPayload = { data: Record<string, number | null>; formato?: 'eur' | 'unidades' | 'porcentaje'; tipo?: 'ejecutivo' | 'estandar'; ventanas?: string[] };

const parseCopilotMetrics = (content: string): CopilotMetricPayload | null => {
  const match = METRICS_MARKER_PATTERN.exec(content);
  if (!match) return null;
  try {
    const decoded = decodeBase64Utf8(match[1]);
    if (!decoded) return null;
    const parsed = JSON.parse(decoded) as CopilotMetricPayload;
    return parsed?.data ? parsed : null;
  } catch {
    return null;
  }
};

const METRIC_LABELS: Record<string, string> = {
  ventas_eur: 'Ventas',
  ventas_periodo_actual: 'Ventas · período actual',
  ventas_periodo_anterior: 'Ventas · período comparable',
  ventas_unidades: 'Unidades vendidas',
  inventario_eur: 'Inventario',
  inventario_unidades: 'Unidades en stock',
  beneficio_eur: 'Beneficio',
  margen_eur: 'MG · margen bruto',
  margen_periodo_actual: 'Margen · período actual',
  margen_periodo_anterior: 'Margen · período comparable',
  margen_pct: 'Margen %',
  mgd_eur: 'MGD · margen en destino',
  mgd_periodo_actual: 'MGD · período actual',
  mgd_periodo_anterior: 'MGD · período comparable',
  mgd_pct: 'Margen en destino %',
  periodo_actual: 'Periodo actual',
  periodo_anterior: 'Periodo anterior',
  variacion_absoluta: 'Variación',
  variacion_pct: 'Variación %',
  diferencia_observada: 'Diferencia observada provisional',
  diferencia_observada_pct: 'Diferencia observada provisional %',
  variacion_pp: 'Variación p.p.',
  variacion_ventas_eur: 'Variación ventas',
  variacion_ventas_pct: 'Variación ventas %',
  variacion_margen_pct: 'Variación margen %',
  sku_con_venta: 'SKU con venta',
  productos: 'Productos',
  clientes: 'Clientes',
  clientes_activos: 'Clientes activos identificados',
  productos_alerta: 'Productos en alerta',
  productos_sobrestock: 'Productos con sobrestock',
};

const formatMetricValue = (key: string, value: number, formato?: CopilotMetricPayload['formato']) => {
  const isPercent = key.includes('pct') || key.includes('_pp') || formato === 'porcentaje' && key.includes('periodo');
  if (isPercent) return `${value.toLocaleString('es-ES', { maximumFractionDigits: 2 })}%`;
  if (key === 'productos' || key === 'sku_con_venta' || key === 'clientes_activos' || key.includes('unidades') || formato === 'unidades') {
    return value.toLocaleString('es-ES', { maximumFractionDigits: 0 });
  }
  if (formato === 'eur' || /(eur|ventas|beneficio|margen|inventario|variacion)/.test(key)) {
    return value.toLocaleString('es-ES', { style: 'currency', currency: 'EUR', maximumFractionDigits: 2 });
  }
  return value.toLocaleString('es-ES', { maximumFractionDigits: 2 });
};

const CopilotMetricCards = ({ content }: { content: string }) => {
  const payload = parseCopilotMetrics(content);
  if (!payload) return null;
  const entries = Object.entries(payload.data).filter(([, value]) => typeof value === 'number' || (payload.tipo === 'ejecutivo' && value === null)).slice(0, 6);
  if (!entries.length) return null;
  const ventanas = Array.isArray(payload.ventanas) ? payload.ventanas.filter(value => typeof value === 'string').slice(0, 2) : [];
  return (
    <>
    {ventanas.length > 0 && (
      <div className="mb-3 flex flex-wrap gap-x-4 gap-y-1 text-xs leading-5 text-slate-600 dark:text-slate-300" aria-label="Períodos del resumen">
        <span><strong className="font-semibold">Período analizado:</strong> {ventanas[0]}</span>
        {ventanas[1] && <span><strong className="font-semibold">Frente a:</strong> {ventanas[1]}</span>}
      </div>
    )}
    <div className="mb-5 grid grid-cols-1 gap-2 min-[360px]:grid-cols-2 sm:gap-3 xl:grid-cols-3">
      {entries.map(([key, value]) => {
        const isVariation = key.startsWith('variacion');
        const positive = value !== null && value >= 0;
        return (
          <div key={key} className="min-w-0 rounded-[14px] border border-black/[0.08] bg-white p-3 sm:p-4 dark:border-slate-700 dark:bg-slate-900/50">
            <p className="text-[12px] font-medium text-[#6e6e73] dark:text-slate-400">{METRIC_LABELS[key] || key.replaceAll('_', ' ')}</p>
            <p className={`ai-tnum mt-2 text-base font-semibold [overflow-wrap:anywhere] sm:text-[20px] ${value === null ? 'text-slate-500' : isVariation ? (positive ? 'text-emerald-600 dark:text-emerald-400' : 'text-red-600 dark:text-red-400') : 'text-[#1d1d1f] dark:text-white'}`}>
              {value === null ? 'No disponible' : formatMetricValue(key, value, payload.formato)}
            </p>
            {value === null && key === 'variacion_ventas_pct' && ventanas[1] && (
              <p className="mt-1 text-xs text-slate-600 dark:text-slate-400">Sin una base comparable verificada</p>
            )}
          </div>
        );
      })}
    </div>
    </>
  );
};

function tieneTarjetas(message: Message) {
  if (message.result) {
    return message.result.perfil === 'ejecutivo_fiscal' ? Boolean(message.result.kpis_fiscales?.length) : Boolean(message.result.tarjetas?.length);
  }
  const metricas = parseCopilotMetrics(message.content);
  return Boolean(metricas && Object.values(metricas.data).some(v => typeof v === 'number' || (v === null && metricas.tipo === 'ejecutivo')));
}

type CopilotFollowup = { label: string; prompt: string };

const parseCopilotFollowups = (content: string): CopilotFollowup[] => {
  const match = FOLLOWUPS_MARKER_PATTERN.exec(content);
  if (!match) return [];
  try {
    const decoded = decodeBase64Utf8(match[1]);
    if (!decoded) return [];
    const parsed = JSON.parse(decoded) as { actions?: CopilotFollowup[] };
    return Array.isArray(parsed?.actions) ? parsed.actions.filter(action => action?.label && action?.prompt).slice(0, 4) : [];
  } catch {
    return [];
  }
};

const CopilotFollowups = ({ content, onSelect, disabled }: { content: string; onSelect: (prompt: string) => void; disabled: boolean }) => {
  const actions = parseCopilotFollowups(content);
  if (!actions.length) return null;
  return (
    <div className="mt-4 flex flex-wrap gap-2" aria-label="Siguientes análisis">
      {actions.map(action => (
        <button
          key={action.label}
          onClick={() => onSelect(action.prompt)}
          disabled={disabled}
          className="inline-flex min-h-9 items-center gap-1.5 rounded-[10px] bg-[#0071e3]/10 px-3 py-1.5 text-[12px] font-medium text-[#0071e3] transition-colors hover:bg-[#0071e3]/15 disabled:cursor-not-allowed disabled:opacity-50 dark:bg-brand-cyan/10 dark:text-brand-cyan"
        >
          {action.label}
          <ArrowRight size={12} />
        </button>
      ))}
    </div>
  );
};

const getCopilotErrorMessage = (error: unknown) => {
  const apiError = error as ChatApiError;
  if (apiError.response?.status === 429) return 'Has alcanzado el límite temporal de consultas. Espera un momento y vuelve a intentarlo.';
  if (apiError.response?.status === 401) return 'Tu sesión ha caducado. Inicia sesión de nuevo para continuar.';
  if (typeof apiError.response?.data?.detail === 'string' && apiError.response.data.detail) return apiError.response.data.detail;
  return 'No he podido completar la consulta. Comprueba la conexión e inténtalo de nuevo.';
};

const MODEL_OPTIONS = [
  { value: 'auto' as const, label: 'Auto', sublabel: 'Selección automática', icon: <Zap size={14} />, desc: 'Ajusta el perfil a la consulta; usa Terra si no puede decidir' },
  { value: 'luna' as const, label: 'Luna', sublabel: 'GPT-5.6 Luna', icon: <Zap size={14} />, desc: 'Ágil para consultas frecuentes' },
  { value: 'terra' as const, label: 'Terra', sublabel: 'Análisis equilibrado', icon: <Brain size={14} />, desc: 'Equilibrio entre análisis, velocidad y coste' },
  { value: 'sol' as const, label: 'Sol', sublabel: 'GPT-5.6 Sol', icon: <Brain size={14} />, desc: 'Máxima profundidad para análisis complejos' },
];

interface CopilotChartConfig {
  type?: 'bar' | 'line' | 'pie';
  title?: string;
  data?: Array<Record<string, string | number | null>>;
  xKey?: string;
  yKey?: string;
  color?: string;
  format?: 'eur' | 'unidades' | 'porcentaje';
  series?: Array<{ key: string; label: string; color?: string }>;
}

const parseCopilotChart = (content: string): CopilotChartConfig | null => {
  const match = CHART_MARKER_PATTERN.exec(content);
  if (!match) return null;
  try {
    const decoded = decodeBase64Utf8(match[1]);
    if (!decoded) return null;
    const parsed = JSON.parse(decoded) as CopilotChartConfig;
    if (!parsed?.type || !Array.isArray(parsed.data) || !parsed.xKey) return null;
    return parsed;
  } catch {
    return null;
  }
};

const CopilotChartRenderer = ({ config, onPunto }: { config: CopilotChartConfig; onPunto?: (valor: string) => void }) => {
  if (!config || !config.type || !config.data) return null;
  const { type, title, data, xKey, yKey, color, format } = config;
  const baseColor = color || COLORS[0];
  const configuredSeries = config.series?.filter(seriesItem => seriesItem.key && seriesItem.label) ?? [];
  const series = configuredSeries.length ? configuredSeries : (yKey ? [{ key: yKey, label: title || yKey, color: baseColor }] : []);
  if ((type === 'bar' || type === 'line') && (!xKey || !series.length)) return null;
  const tooltipFormatter = (value: unknown) => {
    if (value == null || value === '') return 'N/D';
    const numeric = Number(value);
    if (!Number.isFinite(numeric)) return value == null ? '' : String(value);
    if (format === 'unidades') return numeric.toLocaleString('es-ES', { maximumFractionDigits: 0 });
    if (format === 'porcentaje') return `${numeric.toLocaleString('es-ES', { maximumFractionDigits: 2 })}%`;
    return numeric.toLocaleString('es-ES', { style: 'currency', currency: 'EUR', maximumFractionDigits: 0 });
  };

  return (
    <div className="my-6 w-full rounded-[16px] border border-black/[0.08] bg-white p-5 dark:border-slate-700 dark:bg-slate-900">
      {title && <h4 className="mb-4 text-[16px] font-semibold text-[#1d1d1f] dark:text-white">{title}</h4>}
      <div className="h-72 w-full min-w-0">
        <ResponsiveContainer width="100%" height="100%" minWidth={0} initialDimension={{ width: 1, height: 288 }}>
          {type === 'bar' ? (
            <BarChart data={data} margin={{ top: 10, right: 10, left: 0, bottom: 20 }}>
              <CartesianGrid vertical={false} stroke="#d2d2d7" strokeDasharray="4 4" />
              <XAxis dataKey={xKey} tickLine={false} axisLine={false} tick={{ fill: '#86868b', fontSize: 12 }} />
              <YAxis tickLine={false} axisLine={false} tick={{ fill: '#86868b', fontSize: 12 }} />
              <Tooltip formatter={tooltipFormatter} contentStyle={{ backgroundColor: 'var(--ai-surface)', border: '1px solid var(--ai-separator)', borderRadius: '12px', color: 'var(--ai-text)', boxShadow: '0 8px 24px rgba(0,0,0,0.08)' }} />
              {series.length > 1 && <Legend wrapperStyle={{ fontSize: 12 }} />}
              {series.map((seriesItem, index) => (
                <Bar key={seriesItem.key} dataKey={seriesItem.key} name={seriesItem.label} fill={seriesItem.color || COLORS[index % COLORS.length]} radius={[6, 6, 0, 0]} maxBarSize={40} isAnimationActive={false}
                  cursor={onPunto ? 'pointer' : undefined}
                  onClick={onPunto ? (_barra, indice) => onPunto(String(data[indice]?.[xKey ?? ''] ?? '')) : undefined} />
              ))}
            </BarChart>
          ) : type === 'line' ? (
            <LineChart data={data} margin={{ top: 10, right: 10, left: 0, bottom: 20 }}>
              <CartesianGrid vertical={false} stroke="#d2d2d7" strokeDasharray="4 4" />
              <XAxis dataKey={xKey} tickLine={false} axisLine={false} tick={{ fill: '#86868b', fontSize: 12 }} />
              <YAxis tickLine={false} axisLine={false} tick={{ fill: '#86868b', fontSize: 12 }} />
              <Tooltip formatter={tooltipFormatter} contentStyle={{ backgroundColor: 'var(--ai-surface)', border: '1px solid var(--ai-separator)', borderRadius: '12px', color: 'var(--ai-text)', boxShadow: '0 8px 24px rgba(0,0,0,0.08)' }} />
              {series.length > 1 && <Legend wrapperStyle={{ fontSize: 12 }} />}
              {series.map((seriesItem, index) => (
                <Line key={seriesItem.key} type="monotone" dataKey={seriesItem.key} name={seriesItem.label} stroke={seriesItem.color || COLORS[index % COLORS.length]} strokeWidth={2} dot={false} activeDot={{ r: 4, strokeWidth: 2, stroke: '#ffffff' }} isAnimationActive={false} />
              ))}
            </LineChart>
          ) : type === 'pie' ? (
            <PieChart>
              <Tooltip contentStyle={{ backgroundColor: 'var(--ai-surface)', border: '1px solid var(--ai-separator)', borderRadius: '12px', color: 'var(--ai-text)', boxShadow: '0 8px 24px rgba(0,0,0,0.08)' }} />
              <Legend />
              <Pie data={data} dataKey={yKey} nameKey={xKey} cx="50%" cy="50%" outerRadius={80} fill={baseColor} label isAnimationActive={false}>
                {data.map((_, index) => (
                  <Cell key={`cell-${index}`} fill={COLORS[index % COLORS.length]} />
                ))}
              </Pie>
            </PieChart>
          ) : (
            <div className="flex items-center justify-center h-full text-slate-500">Tipo no soportado ({type})</div>
          )}
        </ResponsiveContainer>
      </div>
    </div>
  );
};

const CopilotChartFromMessage = ({ content, result, elegir, deshabilitado }: {
  content: string; result?: CopilotResultView; elegir?: (accion: CopilotAccion) => void; deshabilitado?: boolean;
}) => {
  const [seleccion, setSeleccion] = useState<string | null>(null);
  const opcionesRef = useRef<HTMLDivElement>(null);
  const teclasRef = useRef<HTMLDetailsElement>(null);
  const disparadorRef = useRef<HTMLButtonElement | null>(null);
  const cerrar = useCallback(() => {
    setSeleccion(null);
    const disparador = disparadorRef.current;
    (disparador?.isConnected ? disparador : teclasRef.current?.querySelector('summary'))?.focus();
  }, []);
  useLayoutEffect(() => {
    const panel = opcionesRef.current;
    if (!seleccion || !panel) return;
    panel.querySelector<HTMLButtonElement>('button:not(:disabled)')?.focus();
    const teclado = (evento: KeyboardEvent) => alPulsarEscape(evento, cerrar);
    panel.addEventListener('keydown', teclado);
    return () => panel.removeEventListener('keydown', teclado);
  }, [seleccion, cerrar]);
  const saved = result?.grafico as CopilotChartConfig | undefined;
  const config = result ? saved?.data?.length && (saved.series?.length || saved.yKey) ? saved : null : parseCopilotChart(content);
  if (!config) return null;
  const filas = config.type === 'bar' && elegir
    ? new Map(filasDeGrafico(result?.interaccion, [...new Set(config.data?.map(x => String(x[config.xKey ?? ''] ?? '')))]))
    : new Map();
  const fila = seleccion ? filas.get(seleccion) : undefined;
  return <>
    <CopilotChartRenderer config={config} onPunto={filas.size ? valor => {
      if (filas.has(valor)) { disparadorRef.current = null; setSeleccion(valor); }
    } : undefined} />
    {filas.size > 0 && <details ref={teclasRef} className="mb-2"><summary className="cursor-pointer text-xs">Elegir una barra para explorar</summary>
      <div className="flex flex-wrap gap-2">{[...filas.keys()].map(etiqueta => (
        <button key={etiqueta} type="button" disabled={deshabilitado} onClick={evento => { disparadorRef.current = evento.currentTarget; setSeleccion(etiqueta); }}
          className="min-h-9 rounded border border-slate-300 px-2 text-xs dark:border-slate-600">{etiqueta}</button>
      ))}</div>
    </details>}
    {fila && elegir && <div ref={opcionesRef} className="mb-3 rounded-lg border p-2 dark:border-slate-700" role="group"
      aria-label={`Acciones de barra: ${fila.nombre}`}>
      <p className="text-sm font-semibold">{fila.nombre}</p>
      <OpcionesCopilot fila={fila} elegir={elegir} deshabilitado={deshabilitado} />
      <button type="button" className="min-h-9 px-2 text-xs" onClick={cerrar}>Cerrar acciones de barra</button>
    </div>}
  </>;
};

interface Message {
  ejecucion?: CopilotExecution;
  aclaracion?: CopilotClarification;
  opinion?: CopilotOpinion;
  inicioEnvio?: number;
  id: string;
  role: 'user' | 'ai';
  content: string;
  timestamp: string;
  turn?: CopilotPendingTurn;
  failure?: string;
  result?: CopilotResultView;
}

interface ChatSendResponse {
  ejecucion?: CopilotExecution;
  aclaracion?: CopilotClarification;
  reply: string;
  chat_id: number;
  message_id: number;
  user_message_id?: number; // Older API revisions did not return this id.
  resultado?: CopilotResultView;
  pregunta?: string;
}

const fromHistory = (message: CopilotMessage): Message => ({
  id: message.id.toString(),
  role: message.role === 'assistant' ? 'ai' : 'user',
  content: message.content,
  timestamp: formatMessageTimestamp(message.creado_en),
  turn: message.pending_turn,
  result: message.resultado,
  opinion: message.opinion,
  aclaracion: message.aclaracion,
  ejecucion: message.ejecucion,
});

function OpinionRespuesta({ id, inicial }: { id: string; inicial: CopilotOpinion }) {
  const [opinion, setOpinion] = useState(inicial);
  const [ocupado, setOcupado] = useState(false);
  const [error, setError] = useState(false);
  async function guardar(nueva: CopilotOpinion) {
    setOcupado(true);
    setError(false);
    try {
      await guardarOpinionCopilot(id, nueva);
      setOpinion(nueva);
    } catch {
      setError(true);
    } finally {
      setOcupado(false);
    }
  }
  return (
    <div className="mt-2 flex flex-wrap items-center gap-2 text-xs" aria-label="Valorar respuesta">
      {(['bien', 'mal'] as const).map(valor => (
        <button key={valor} type="button" className="rounded border border-slate-400 px-2 py-1 aria-pressed:bg-slate-200 dark:aria-pressed:bg-slate-700"
          disabled={ocupado} aria-label={valor === 'bien' ? 'Respuesta útil' : 'Respuesta mejorable'}
          aria-pressed={opinion.valor === valor} onClick={() => void guardar({ valor, motivo: null })}>
          {valor === 'bien' ? '👍' : '👎'}
        </button>
      ))}
      {opinion.valor && (
        <select aria-label="Motivo opcional" className="rounded border border-slate-400 bg-transparent p-1"
          disabled={ocupado} value={opinion.motivo ?? ''}
          onChange={e => void guardar({ ...opinion, motivo: (e.target.value || null) as CopilotOpinion['motivo'] })}>
          <option value="">Motivo (opcional)</option>
          <option value="util">Me resultó útil</option>
          <option value="no_respondio">No respondió a la pregunta</option>
          <option value="cifra">La cifra parece incorrecta</option>
          <option value="periodo">Período o filtro incorrecto</option>
          <option value="otro">Otro</option>
        </select>
      )}
      {error && <span role="alert">No se pudo guardar la valoración.</span>}
    </div>
  );
}

function MedirPrimeraTarjeta({ id, inicio }: { id: string; inicio: number }) {
  useEffect(() => {
    if (document.visibilityState !== 'visible') return;
    let segundo = 0;
    const primero = requestAnimationFrame(() => {
      segundo = requestAnimationFrame(() => {
        const ms = Math.round(performance.now() - inicio);
        if (ms <= 600_000) void registrarPrimeraTarjeta(id, ms).catch(() => undefined);
      });
    });
    return () => { cancelAnimationFrame(primero); cancelAnimationFrame(segundo); };
  }, [id, inicio]);
  return null;
}

const draftKey = (chatId: number | null) => chatId === null ? 'new' : String(chatId);
const EMPTY_DRAFT = { text: '', editing: false };

const formatMessageTimestamp = (value: Date | string = new Date()) => {
  const date = typeof value === 'string' ? new Date(value) : value;
  if (Number.isNaN(date.getTime())) return '';
  const pad = (number: number) => number.toString().padStart(2, '0');
  return `${pad(date.getHours())}:${pad(date.getMinutes())} ${pad(date.getDate())}-${pad(date.getMonth() + 1)}-${date.getFullYear()}`;
};

const now = () => formatMessageTimestamp();

const createGreetingMessage = (capabilities: CopilotCapabilities | null): Message => {
  const intro = capabilities?.inventario_disponible
    ? 'También tengo inventario disponible para analizar cobertura, roturas y capital inmovilizado.'
    : 'Actualmente trabajaré con ventas, rentabilidad y ABC comercial. Las funciones de stock, cobertura y ABCXYZ se activarán cuando cargues inventario.';
  return {
    id: 'greeting',
    role: 'ai',
    content: `¡Hola! Soy tu **AI Copilot** de Supply Chain. Estoy conectado a tus datos en tiempo real.\n\n${intro}\n\n- [¿Cómo va la empresa este mes?](#prompt:${encodeURIComponent('¿Cómo va la empresa este mes?')})\n- [¿Qué familias y SKU explican las mayores caídas?](#prompt:${encodeURIComponent('Compara las ventas de este mes con el mes anterior y muestra qué familias y SKU explican las mayores caídas')})\n- [¿Qué productos clase A necesitan revisión comercial?](#prompt:${encodeURIComponent('Identifica los productos clase A que más han caído en los últimos 30 días')})`,
    timestamp: now(),
  };
};

interface ChatApiError {
  response?: {
    status?: number;
    data?: { detail?: string };
  };
}

const CopyButton = ({ text }: { text: string }) => {
  const [copied, setCopied] = useState(false);
  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(cleanCopilotContent(text));
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      setCopied(false);
    }
  };
  return (
    <button
      onClick={handleCopy}
      className="absolute right-2 top-2 rounded-[8px] bg-[#f5f5f7] p-1.5 text-[#6e6e73] opacity-100 transition-opacity hover:text-[#0071e3] md:opacity-0 md:group-hover:opacity-100 dark:bg-slate-700 dark:text-slate-400"
      title="Copiar respuesta"
    >
      {copied ? <Check size={13} className="text-emerald-500" /> : <Copy size={13} />}
    </button>
  );
};

type AvanceCopilot = {
  aclaracion?: CopilotClarification;
  interpretacion: string;
  bloques: { id: number; nombre: string; estado: string }[];
  evidencia?: 'iniciado' | 'verificado' | 'sustituido';
  narracion: string;
  vista: CopilotResultView;
};

function avanceInicial(): AvanceCopilot {
  return { interpretacion: '', bloques: [], narracion: '',
    vista: { version: 1, metrica: 'Resultado', unidad: 'eur', periodo_actual: null, periodo_anterior: null,
      ultimo_dato: null, aviso: null, filtros: [], bloques: [] } };
}

function actualizarAvance(prev: AvanceCopilot, evento: CopilotStreamEvent): AvanceCopilot {
  switch (evento.tipo) {
    case 'clarification': return { ...prev, aclaracion: evento };
    case 'interpretation': return { ...prev, interpretacion: evento.texto };
    case 'block_started':
    case 'block_done':
    case 'block_failed': return { ...prev, bloques: [...prev.bloques.filter(b => b.id !== evento.id),
      { id: evento.id, nombre: evento.nombre, estado: evento.tipo }].sort((a, b) => a.id - b.id) };
    case 'cards': return { ...prev, vista: { ...prev.vista,
      ...(evento.fiscales ? { perfil: 'ejecutivo_fiscal', kpis_fiscales: evento.fiscales, periodo_anterior: evento.periodo_anterior ?? null }
        : { tarjetas: evento.tarjetas }) } };
    case 'table': return { ...prev, vista: { ...prev.vista,
      bloques: [...prev.vista.bloques.filter(b => b.clave !== evento.bloque.clave), evento.bloque] } };
    case 'chart': return { ...prev, vista: { ...prev.vista, grafico: evento.grafico } };
    case 'narrative_delta': return { ...prev, narracion: (prev.narracion + evento.texto).slice(0, 40_000) };
    case 'evidence_check': return { ...prev, evidencia: evento.estado,
      narracion: evento.estado === 'sustituido' ? (evento.texto ?? '') : prev.narracion };
    default: return prev;
  }
}

function ThinkingIndicator({ avance, tarjetaPintada, anclarTarjeta }: {
  avance: AvanceCopilot; tarjetaPintada: () => void; anclarTarjeta: (elemento: HTMLElement) => void;
}) {
  const hayTarjeta = Boolean(avance.vista.tarjetas?.length || avance.vista.kpis_fiscales?.length);
  const tarjetaRef = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    if (hayTarjeta && tarjetaRef.current) anclarTarjeta(tarjetaRef.current);
  }, [hayTarjeta, anclarTarjeta]);
  useEffect(() => {
    const nodo = tarjetaRef.current;
    if (!hayTarjeta || !nodo || document.visibilityState !== 'visible') return;
    let frame = 0;
    const observador = new IntersectionObserver(entradas => {
      if (entradas.some(e => e.isIntersecting)) {
        observador.disconnect();
        frame = requestAnimationFrame(tarjetaPintada);
      }
    });
    observador.observe(nodo);
    return () => { observador.disconnect(); cancelAnimationFrame(frame); };
  }, [hayTarjeta, tarjetaPintada]);
  const ultimo = avance.bloques.at(-1);
  const progreso = avance.aclaracion?.texto ?? (avance.evidencia === 'iniciado' ? 'Comprobando cifras…'
    : avance.evidencia === 'sustituido' ? 'La narración no pasó la comprobación. Se muestra el resultado calculado.'
    : avance.evidencia === 'verificado' ? 'Cifras comprobadas. Guardando la respuesta…'
    : ultimo?.estado === 'block_started' ? `Consultando: ${ultimo.nombre}…`
    : ultimo?.estado === 'block_failed' ? `No se pudo calcular: ${ultimo.nombre}.`
    : ultimo ? `Datos recibidos: ${ultimo.nombre}.` : 'Esperando la respuesta de Copilot…');
  return (
    <div className="min-w-0 rounded-xl border border-slate-200 bg-white px-4 py-3 text-sm text-slate-600 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-300">
      <div role="status" aria-live="polite">
        {avance.interpretacion && <p className="mb-1 font-semibold">{avance.interpretacion}</p>}
        <p className="mb-2 flex items-center gap-2"><Loader2 size={16} aria-hidden="true" className="motion-safe:animate-spin" />{progreso}</p>
      </div>
      <div ref={tarjetaRef}>
        {avance.vista.perfil === 'ejecutivo_fiscal' ? <CopilotFiscalCards result={avance.vista} /> : <CopilotResultCards result={avance.vista} />}
      </div>
      <CopilotResultTables result={avance.vista} />
      <CopilotChartFromMessage content="" result={avance.vista} />
      {avance.narracion && <div className="mt-3 border-t border-slate-200 pt-2 dark:border-slate-700">
        <p className="mb-1 text-xs font-medium">{avance.evidencia === 'sustituido' ? 'Resultado calculado' : 'Narración provisional'}</p>
        <p className="whitespace-pre-wrap break-words">{avance.narracion}</p>
      </div>}
    </div>
  );
}

export const AiCopilot = () => {
  const access = useAccess();
  const canUseLibrary = access.secciones.includes('libreria');
  const canUseBriefing = access.secciones.includes('ai-control');
  const clavePerfil = `copilot:perfil:${access.empresa_id ?? ''}:${access.id}`;
  const [vistas, setVistas] = useState<CopilotVistaFijada[]>([]);
  const [briefing, setBriefing] = useState<CopilotBriefing | null>(null);
  const [guardandoAccion, setGuardandoAccion] = useState(false);
  const visita = useRef<{ clave: string; consulta: Promise<CopilotBriefing> } | null>(null);
  useEffect(() => {
    let vigente = true;
    listarCopilotVistas().then(v => { if (vigente) setVistas(v); }).catch(() => undefined);
    if (canUseBriefing) {
      if (visita.current?.clave !== clavePerfil) {
        visita.current = { clave: clavePerfil, consulta: abrirCopilotBriefing() };
      }
      visita.current.consulta.then(b => { if (vigente) setBriefing(b); }).catch(() => undefined);
    }
    return () => { vigente = false; };
  }, [canUseBriefing, clavePerfil]);
  const [descargandoRouter, setDescargandoRouter] = useState(false);
  const [chats, setChats] = useState<CopilotChat[]>([]);
  const [currentChatId, setCurrentChatId] = useState<number | null>(null);
  const viewedOwner = chats.find(chat => chat.id === currentChatId)?.nombre_usuario;
  const readOnlyChat = Boolean(viewedOwner);
  const [messages, setMessages] = useState<Message[]>([]);
  const [drafts, setDrafts] = useState<Record<string, typeof EMPTY_DRAFT>>({});
  const draft = drafts[draftKey(currentChatId)] ?? EMPTY_DRAFT;
  const { text: input, editing: isEditingPrompt } = draft;
  const updateDraft = (patch: Partial<typeof EMPTY_DRAFT>) => {
    const key = draftKey(currentChatId);
    setDrafts(previous => ({ ...previous, [key]: { ...(previous[key] ?? EMPTY_DRAFT), ...patch } }));
  };
  const [isLoading, setIsLoading] = useState(false);
  const [avance, setAvance] = useState<AvanceCopilot>(avanceInicial);
  const inicioFlujo = useRef<number | null>(null);
  const primeraTarjeta = useRef<number | null>(null);
  const tarjetaPintada = useCallback(() => {
    if (inicioFlujo.current !== null && primeraTarjeta.current === null) {
      primeraTarjeta.current = Math.round(performance.now() - inicioFlujo.current);
    }
  }, []);
  const [isLoadingChats, setIsLoadingChats] = useState(true);
  const [isLoadingMessages, setIsLoadingMessages] = useState(false);
  const [chatError, setChatError] = useState<string | null>(null);
  const [sendingRequestId, setSendingRequestId] = useState<string | null>(null);
  const [exportingMessage, setExportingMessage] = useState<string | null>(null);
  const [exportingChat, setExportingChat] = useState<'csv' | 'xlsx' | 'pdf' | null>(null);
  const [isSidebarOpen, setIsSidebarOpen] = useState(false);
  const [desktopHistoryOpen, setDesktopHistoryOpen] = useState(true);
  const [isContextModalOpen, setIsContextModalOpen] = useState(false);
  const [businessContext, setBusinessContext] = useState('');
  const [isLoadingContext, setIsLoadingContext] = useState(false);
  const [businessContextReady, setBusinessContextReady] = useState(false);
  const [isSavingContext, setIsSavingContext] = useState(false);
  const [contextSaveError, setContextSaveError] = useState<string | null>(null);
  const [isUploading, setIsUploading] = useState(false);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const [preferencia, guardarPreferencia] = useState<{ clave: string; perfil: CopilotProfile } | null>(null);
  const almacenada = useSyncExternalStore<CopilotProfile>(suscribirPreferencias, () => {
    try {
      return MODEL_OPTIONS.find(opt => opt.value === localStorage.getItem(clavePerfil))?.value ?? 'auto';
    } catch { return 'auto'; }
  }, () => 'auto');
  const modelPreference: CopilotProfile = preferencia?.clave === clavePerfil ? preferencia.perfil : almacenada;
  function setModelPreference(perfil: CopilotProfile) {
    guardarPreferencia({ clave: clavePerfil, perfil });
    try { localStorage.setItem(clavePerfil, perfil); } catch { /* La selección sigue activa en esta sesión. */ }
  }
  const [showSuggestions, setShowSuggestions] = useState(true);
  const [capabilities, setCapabilities] = useState<CopilotCapabilities | null>(null);
  // LibrerIA docs
  const [libDocs, setLibDocs] = useState<LibreriaDocument[]>([]);
  const [selectedLibDocIds, setSelectedLibDocIds] = useState<number[]>([]);
  const [showLibPanel, setShowLibPanel] = useState(false);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const enfocarEntrada = useCallback(() => inputRef.current?.focus(), []);
  const mobileHistoryButtonRef = useRef<HTMLButtonElement>(null);
  const mobileHistoryCloseRef = useRef<HTMLButtonElement>(null);
  const desktopHistoryButtonRef = useRef<HTMLButtonElement>(null);
  const historyPanelRef = useRef<HTMLDivElement>(null);
  const historyRequestRef = useRef(0);
  const contextRequestRef = useRef(0);
  const sendingRef = useRef(false);
  const localFailuresRef = useRef(new Map<string, { chatId: number | null; message: Message }>());
  const feedRef = useRef<HTMLDivElement>(null);
  const followNewMessagesRef = useRef(true);
  const pendingScrollRef = useRef<'start' | 'end' | 'latest' | null>(null);
  const [showJumpToLatest, setShowJumpToLatest] = useState(false);

  const suggestions = capabilities?.inventario_disponible
    ? [...SALES_SUGGESTIONS, ...INVENTORY_SUGGESTIONS]
    : SALES_SUGGESTIONS;

  const latestMessage = messages.at(-1);

  const closeMobileHistory = useCallback(() => {
    setIsSidebarOpen(false);
    mobileHistoryButtonRef.current?.focus({ preventScroll: true });
  }, []);

  useEffect(() => {
    const handleEscape = (event: KeyboardEvent) => {
      if (event.key !== 'Escape' || isContextModalOpen) return;
      const desktop = window.matchMedia('(min-width: 64rem)').matches;
      if (!desktop && isSidebarOpen) closeMobileHistory();
      if (desktop && desktopHistoryOpen && event.target instanceof Node && historyPanelRef.current?.contains(event.target)) {
        setDesktopHistoryOpen(false);
        desktopHistoryButtonRef.current?.focus({ preventScroll: true });
      }
    };
    window.addEventListener('keydown', handleEscape);
    return () => window.removeEventListener('keydown', handleEscape);
  }, [closeMobileHistory, desktopHistoryOpen, isContextModalOpen, isSidebarOpen]);

  const restoreMessages = useCallback((chatId: number | null, history: CopilotMessage[], capabilities: CopilotCapabilities | null) => {
    const restored = history.map(fromHistory);
    const known = new Set(history.map(message => message.request_id));
    for (const [requestId, entry] of localFailuresRef.current) {
      if (known.has(requestId)) localFailuresRef.current.delete(requestId);
      else if (entry.chatId === chatId) restored.push(entry.message);
    }
    return restored.length ? restored : [createGreetingMessage(capabilities)];
  }, []);

  const syncFeedPosition = useCallback(() => {
    const feed = feedRef.current;
    if (!feed) return;
    const nearEnd = feed.scrollHeight - feed.scrollTop - feed.clientHeight <= 48;
    followNewMessagesRef.current = nearEnd;
    const latestTop = feed.querySelector('[data-copilot-latest="true"]')?.getBoundingClientRect().top;
    const viewport = feed.getBoundingClientRect();
    setShowJumpToLatest(isLoading || latestTop === undefined
      ? !nearEnd
      : latestTop < viewport.top || latestTop >= viewport.bottom - 48);
  }, [isLoading]);

  const jumpToLatest = useCallback((moveFocus = false) => {
    const feed = feedRef.current;
    if (!feed) return;
    const latest = feed.querySelector<HTMLElement>('[data-copilot-latest="true"]');
    if (isLoading || !latest) {
      if (moveFocus) feed.focus({ preventScroll: true });
      feed.scrollTop = feed.scrollHeight;
      return;
    }
    if (moveFocus) latest.focus({ preventScroll: true });
    feed.scrollTop += latest.getBoundingClientRect().top - feed.getBoundingClientRect().top - 12;
  }, [isLoading]);

  const anclarTarjeta = useCallback((elemento: HTMLElement) => {
    const feed = feedRef.current;
    if (feed && followNewMessagesRef.current) {
      const top = elemento.getBoundingClientRect().top - feed.getBoundingClientRect().top;
      if (top >= feed.clientHeight - 48) feed.scrollTop += top - 12;
    }
  }, []);

  useLayoutEffect(() => {
    const feed = feedRef.current;
    if (!feed || isLoadingChats || isLoadingMessages) return;
    const pending = pendingScrollRef.current;
    pendingScrollRef.current = null;
    if (pending === 'start') feed.scrollTop = 0;
    if (pending === 'end') feed.scrollTop = feed.scrollHeight;
    if (pending === 'latest') jumpToLatest();
    // Re-check after layout even if assigning scrollTop didn't emit a scroll event.
    const frame = window.requestAnimationFrame(syncFeedPosition);
    const observer = new ResizeObserver(syncFeedPosition);
    observer.observe(feed);
    return () => {
      window.cancelAnimationFrame(frame);
      observer.disconnect();
    };
  }, [messages, isLoadingChats, isLoadingMessages, jumpToLatest, syncFeedPosition]);

  // Cargar documentos LibrerIA disponibles
  useEffect(() => {
    if (!canUseLibrary) return;
    let active = true;
    getLibreriaDocuments().then(docs => { if (active) setLibDocs(docs); }).catch(console.error);
    return () => { active = false; };
  }, [canUseLibrary]);

  useEffect(() => {
    let cancelled = false;
    getCopilotCapabilities().then(data => { if (!cancelled) setCapabilities(data); }).catch(() => { /* Optional suggestions. */ });
    getCopilotChats()
      .then(async chatList => {
        if (cancelled) return;
        setChats(chatList);
        const firstChat = chatList.find(chat => !chat.nombre_usuario);
        if (!firstChat) {
          setMessages(restoreMessages(null, [], null));
          setShowSuggestions(true);
          return;
        }
        setCurrentChatId(firstChat.id);
        const history = await getCopilotChatHistory(firstChat.id);
        if (cancelled) return;
        pendingScrollRef.current = history.length ? 'latest' : 'start';
        setMessages(restoreMessages(firstChat.id, history, null));
        setShowSuggestions(history.length === 0);
      })
      .catch(error => {
        if (!cancelled) {
          setChatError(getCopilotErrorMessage(error));
        }
      })
      .finally(() => {
        if (!cancelled) setIsLoadingChats(false);
      });
    return () => { cancelled = true; };
  }, [restoreMessages]);

  const selectChat = async (chatId: number) => {
    if (sendingRef.current || isLoadingChats || (chatId === currentChatId && (isLoadingMessages || !chatError))) return;
    const requestVersion = ++historyRequestRef.current;
    setCurrentChatId(chatId);
    setMessages([]);
    setShowSuggestions(false);
    setChatError(null);
    setIsLoadingMessages(true);
    if (isSidebarOpen && !window.matchMedia('(min-width: 64rem)').matches) closeMobileHistory();
    try {
      const history = await getCopilotChatHistory(chatId);
      if (requestVersion !== historyRequestRef.current) return;
      pendingScrollRef.current = history.length ? 'latest' : 'start';
      const restored = chats.find(chat => chat.id === chatId)?.nombre_usuario
        ? history.map(fromHistory) : restoreMessages(chatId, history, capabilities);
      setMessages(restored);
      setShowSuggestions(restored[0]?.id === 'greeting');
    } catch {
      if (requestVersion !== historyRequestRef.current) return;
      setChatError('No se pudo cargar este chat. Inténtalo de nuevo.');
    } finally {
      if (requestVersion === historyRequestRef.current) setIsLoadingMessages(false);
    }
  };

  const startNewChat = () => {
    if (sendingRef.current || isLoadingChats) return;
    ++historyRequestRef.current;
    setIsLoadingMessages(false);
    setCurrentChatId(null);
    pendingScrollRef.current = 'start';
    const restored = restoreMessages(null, [], capabilities);
    setMessages(restored);
    setShowSuggestions(restored[0]?.id === 'greeting');
    setSelectedLibDocIds([]);
    setChatError(null);
    if (isSidebarOpen && !window.matchMedia('(min-width: 64rem)').matches) closeMobileHistory();
  };

  const handleDeleteChat = async (e: React.MouseEvent, chatId: number) => {
    e.stopPropagation();
    if (chats.find(chat => chat.id === chatId)?.nombre_usuario) return;
    if (!window.confirm('¿Seguro que quieres eliminar este chat?')) return;
    const navigationAtDelete = historyRequestRef.current;
    try {
      await deleteCopilotChat(chatId);
      const remaining = chats.filter(c => c.id !== chatId);
      setChats(previous => previous.filter(chat => chat.id !== chatId));
      setDrafts(previous => Object.fromEntries(Object.entries(previous).filter(([key]) => key !== draftKey(chatId))));
      for (const [requestId, entry] of localFailuresRef.current) {
        if (entry.chatId === chatId) localFailuresRef.current.delete(requestId);
      }
      if (currentChatId === chatId && navigationAtDelete === historyRequestRef.current) {
        if (remaining.length > 0) selectChat(remaining[0].id);
        else startNewChat();
      }
    } catch (error) {
      setChatError(getCopilotErrorMessage(error));
    }
  };

  const handleRenameChat = async (e: React.MouseEvent, chat: CopilotChat) => {
    e.stopPropagation();
    if (chat.nombre_usuario) return;
    const titulo = window.prompt('Nombre del chat', chat.titulo)?.trim();
    if (!titulo || titulo === chat.titulo) return;
    try {
      const renamed = await renameCopilotChat(chat.id, titulo);
      setChats(prev => prev.map(item => item.id === chat.id ? renamed : item));
    } catch (error) {
      setChatError(getCopilotErrorMessage(error));
    }
  };

  const handleSend = async (textOverride?: string, retry?: Message, refreshMessageId?: number,
    confirmacion?: { aclaracion_message_id: number; aclaracion_indice: number }, perfilReintento?: 'terra' | 'sol',
    visual?: CopilotTurnoVisual) => {
    const userText = (retry?.content ?? textOverride ?? input).trim();
    if (!userText || readOnlyChat || sendingRef.current || isLoadingChats || isLoadingMessages) return;
    sendingRef.current = true;
    const originChatId = currentChatId;
    if (textOverride === undefined && !retry) updateDraft(EMPTY_DRAFT);
    setShowSuggestions(false);
    setChatError(null);

    const turn = retry?.turn ?? {
      request_id: crypto.randomUUID(), model_preference: perfilReintento ?? modelPreference, libreria_doc_ids: canUseLibrary ? [...selectedLibDocIds] : [],
      refresh_message_id: refreshMessageId,
      perfil_reintento: perfilReintento,
      ...confirmacion,
      ...visual,
    };
    const userMessage: Message = { id: retry?.id ?? turn.request_id, role: 'user', content: userText, timestamp: retry?.timestamp ?? now(), turn };
    followNewMessagesRef.current = true;
    pendingScrollRef.current = 'end';
    setMessages(prev => retry ? prev.map(message => message.id === retry.id ? userMessage : message) : [...prev, userMessage]);
    setSendingRequestId(turn.request_id);
    primeraTarjeta.current = null;
    setAvance(avanceInicial());
    setIsLoading(true);

    try {
      const inicioEnvio = relojEnvio();
      inicioFlujo.current = inicioEnvio;
      const historyPayload = [{ role: 'user', content: userText }];
      const resultado = await enviarCopilot<ChatSendResponse>({
        chat_id: originChatId,
        request_id: turn.request_id,
        structured: true,
        refresh_message_id: turn.refresh_message_id,
        perfil_reintento: turn.perfil_reintento,
        aclaracion_message_id: turn.aclaracion_message_id,
        aclaracion_indice: turn.aclaracion_indice,
        accion_message_id: turn.accion_message_id,
        accion_id: turn.accion_id,
        vista_fijada_id: turn.vista_fijada_id,
        senal_id: turn.senal_id,
        history: historyPayload,
        model_preference: turn.model_preference,
        libreria_doc_ids: turn.libreria_doc_ids,
      }, evento => setAvance(anterior => actualizarAvance(anterior, evento)));
      const response = { data: resultado };
      const medida = primeraTarjeta.current;
      if (medida !== null && resultado.message_id && medida <= 600_000) {
        void registrarPrimeraTarjeta(String(resultado.message_id), medida).catch(() => undefined);
      }

      const aiMsg: Message = {
        id: response.data.message_id ? response.data.message_id.toString() : crypto.randomUUID(),
        role: 'ai',
        content: response.data.reply,
        result: response.data.resultado,
        aclaracion: response.data.aclaracion,
        ejecucion: response.data.ejecucion,
        inicioEnvio: medida === null ? inicioEnvio : undefined,
        opinion: response.data.message_id ? { valor: null, motivo: null } : undefined,
        timestamp: now(),
      };
      pendingScrollRef.current = followNewMessagesRef.current ? 'latest' : null;
      localFailuresRef.current.delete(turn.request_id);
      setMessages(prev => {
        const answered = prev.map(message => message.id === userMessage.id
          ? { ...message, id: String(response.data.user_message_id ?? message.id), content: response.data.pregunta ?? message.content, turn: undefined, failure: undefined }
          : message);
        return answered.some(message => message.id === aiMsg.id) ? answered : [...answered, aiMsg];
      });
      setChatError(null);

      if (originChatId === null && response.data.chat_id) {
        const realChatId = response.data.chat_id;
        setDrafts(({ new: unsaved, ...previous }) => unsaved ? { ...previous, [draftKey(realChatId)]: unsaved } : previous);
        const otherFirstSends = new Set(localFailuresRef.current.keys());
        setMessages(previous => previous.filter(message => !message.turn || !otherFirstSends.has(message.turn.request_id)));
        setCurrentChatId(realChatId);
        getCopilotChats().then(setChats).catch(console.error);
      } else {
        setChats(prev => {
          const chat = prev.find(c => c.id === currentChatId);
          if (chat) {
            const filtered = prev.filter(c => c.id !== currentChatId);
            return [{ ...chat, actualizado_en: new Date().toISOString() }, ...filtered];
          }
          return prev;
        });
      }
    } catch (error) {
      const status = (error as ChatApiError).response?.status;
      const failure = !status
        ? 'No se pudo confirmar la respuesta. Reintentar comprobará si ya está guardada.'
        : getCopilotErrorMessage(error);
      const failedMessage = { ...userMessage, failure };
      localFailuresRef.current.set(turn.request_id, { chatId: originChatId, message: failedMessage });
      setMessages(prev => prev.map(message => message.id === userMessage.id ? failedMessage : message));
    } finally {
      inicioFlujo.current = null;
      sendingRef.current = false;
      setSendingRequestId(null);
      setIsLoading(false);
      if (document.activeElement === document.body) inputRef.current?.focus({ preventScroll: true });
    }
  };

  const downloadExport = async (messageId: string, format: 'csv' | 'xlsx' | 'pdf', saved = false) => {
    if (readOnlyChat) return;
    try {
      setExportingMessage(`${messageId}-${format}`);
      const response = await api.get(`/copilot/chat/message/${messageId}/export?format=${format}`, { responseType: 'blob' });
      const url = window.URL.createObjectURL(response.data);
      const link = document.createElement('a');
      link.href = url;
      link.setAttribute('download', `${saved ? 'resultado_copilot' : format === 'pdf' ? 'informe_copilot' : 'exportacion_ia'}_${messageId}.${format}`);
      document.body.appendChild(link);
      link.click();
      link.parentNode?.removeChild(link);
      window.setTimeout(() => window.URL.revokeObjectURL(url), 1000);
    } catch (error) {
      const status = (error as { response?: { status?: number } })?.response?.status;
      setChatError(status === 409
        ? 'No se puede descargar esta respuesta antigua. Pulsa «Regenerar con datos actuales».'
        : getCopilotErrorMessage(error));
    } finally {
      setExportingMessage(null);
    }
  };

  const descargarInformeRouter = async () => {
    setDescargandoRouter(true);
    try {
      const { data } = await api.get<Blob>('/copilot/router/informe-semanal?formato=md', { responseType: 'blob' });
      const url = URL.createObjectURL(data);
      const enlace = document.createElement('a');
      enlace.href = url;
      enlace.download = 'copilot-router-semanal.md';
      enlace.click();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch {
      setChatError('No se pudo descargar el informe semanal de Copilot.');
    } finally {
      setDescargandoRouter(false);
    }
  };

  const elegirAccion = (messageId: string, accion: CopilotAccion) => {
    const visual = turnoParaAccion(Number(messageId), accion);
    if (visual) void handleSend(accion.texto ?? accion.etiqueta, undefined, undefined, undefined, undefined, visual);
  };

  const invertirVista = async (messageId: string) => {
    setGuardandoAccion(true);
    setChatError(null);
    try {
      const previa = vistas.find(v => v.refresh_message_id === Number(messageId));
      if (previa) {
        await quitarCopilotVista(previa.id);
        setVistas(actual => actual.filter(v => v.id !== previa.id));
      } else {
        const nueva = await fijarCopilotVista(Number(messageId));
        setVistas(actual => [nueva, ...actual.filter(v => v.id !== nueva.id)]);
      }
    } catch (error) {
      setChatError(getCopilotErrorMessage(error));
    } finally { setGuardandoAccion(false); }
  };

  const alternarBriefing = async (activo: boolean) => {
    setGuardandoAccion(true);
    try {
      await cambiarCopilotBriefing(activo);
      setBriefing(anterior => anterior ? { ...anterior, activo, senales: activo ? anterior.senales : [] } : null);
    } catch (error) {
      setChatError(getCopilotErrorMessage(error));
    } finally { setGuardandoAccion(false); }
  };

  const downloadChatExport = async (format: 'csv' | 'xlsx' | 'pdf') => {
    if (!currentChatId || readOnlyChat) return;
    try {
      setExportingChat(format);
      const response = await api.get(`/copilot/chats/${currentChatId}/export?format=${format}`, { responseType: 'blob' });
      const url = window.URL.createObjectURL(new Blob([response.data]));
      const link = document.createElement('a');
      link.href = url;
      link.setAttribute('download', `conversacion_copilot_${currentChatId}.${format}`);
      document.body.appendChild(link);
      link.click();
      link.parentNode?.removeChild(link);
      window.URL.revokeObjectURL(url);
    } catch (error) {
      setChatError(getCopilotErrorMessage(error));
    } finally {
      setExportingChat(null);
    }
  };

  const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.nativeEvent.isComposing) return;
    if (e.key === 'Enter' && !e.shiftKey && input.trim()) {
      e.preventDefault();
      handleSend();
    }
  };

  const openContextModal = async () => {
    const version = ++contextRequestRef.current;
    setIsContextModalOpen(true);
    setIsLoadingContext(true);
    setBusinessContextReady(false);
    setContextSaveError(null);
    setUploadError(null);
    try {
      const value = await getBusinessContext();
      if (version !== contextRequestRef.current) return;
      setBusinessContext(value);
      setBusinessContextReady(true);
    } catch {
      if (version === contextRequestRef.current) setContextSaveError('No se pudo leer el contexto. Vuelve a cargarlo antes de editar o guardar.');
    } finally {
      if (version === contextRequestRef.current) setIsLoadingContext(false);
    }
  };

  const handleSaveContext = async () => {
    if (!businessContextReady || isLoadingContext || isUploading) return;
    try {
      setIsSavingContext(true);
      setContextSaveError(null);
      await updateBusinessContext(businessContext);
      setIsContextModalOpen(false);
    } catch (error) {
      console.error('Error guardando contexto');
      setContextSaveError(getCopilotErrorMessage(error));
    } finally {
      setIsSavingContext(false);
    }
  };

  const handleFileUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file || !businessContextReady || isLoadingContext) return;
    setUploadError(null);
    if (file.size > 1048576) { setUploadError('El archivo excede el límite máximo de 1MB.'); return; }
    try {
      setIsUploading(true);
      const response = await uploadBusinessDocument(file);
      if (response.success) {
        setBusinessContext(response.full_context);
        setUploadError(null);
      }
    } catch (error: unknown) {
      setUploadError(getCopilotErrorMessage(error));
    } finally {
      setIsUploading(false);
      if (fileInputRef.current) fileInputRef.current.value = '';
    }
  };

  const toggleLibDoc = (docId: number) => {
    setSelectedLibDocIds(prev =>
      prev.includes(docId)
        ? prev.filter(id => id !== docId)
        : prev.length >= MAX_SELECTED_LIB_DOCS
          ? prev
          : [...prev, docId]
    );
    if (!selectedLibDocIds.includes(docId) && selectedLibDocIds.length >= MAX_SELECTED_LIB_DOCS) {
      setChatError(`Puedes seleccionar como máximo ${MAX_SELECTED_LIB_DOCS} documentos de LibrerIA.`);
    }
  };

  const activeModel = MODEL_OPTIONS.find(m => m.value === modelPreference)!;


  return (
    <div className="copilot-apple relative flex h-[calc(100dvh-6rem)] w-full min-w-0 flex-col gap-2 lg:flex-row lg:gap-5 motion-safe:animate-in motion-safe:fade-in duration-500">

      {/* Botón Móvil Sidebar */}
      <div className="lg:hidden mb-2 flex items-center justify-between">
        <h1 className="flex items-center gap-2 text-[20px] font-semibold tracking-[-0.01em] text-[#1d1d1f] dark:text-white">
          <Bot className="text-brand-blue dark:text-brand-cyan" size={24} /> AI Copilot
        </h1>
        <div className="flex items-center gap-2">
          <button
            onClick={openContextModal}
            className="rounded-[10px] border border-black/[0.08] bg-white p-2 text-[#0071e3] dark:border-slate-700 dark:bg-slate-800 dark:text-brand-cyan"
            title="Abrir Cerebro del Negocio"
            aria-label="Abrir Cerebro del Negocio"
          >
            <BookOpen size={20} />
          </button>
          <button
            ref={mobileHistoryButtonRef}
            onClick={() => {
              if (isSidebarOpen) closeMobileHistory();
              else {
                setIsSidebarOpen(true);
                requestAnimationFrame(() => mobileHistoryCloseRef.current?.focus({ preventScroll: true }));
              }
            }}
            className="rounded-[10px] border border-black/[0.08] bg-white p-2 dark:border-slate-700 dark:bg-slate-800"
            title="Abrir historial"
            aria-label="Abrir historial"
            aria-expanded={isSidebarOpen}
            aria-controls="copilot-chat-history"
          >
            <Menu size={20} className="text-slate-700 dark:text-slate-300" />
          </button>
        </div>
      </div>

      {/* Backdrop para móvil */}
      {isSidebarOpen && (
        <button
          type="button"
          className="fixed inset-0 bg-slate-900/50 backdrop-blur-sm z-10 lg:hidden"
          onClick={closeMobileHistory}
          aria-label="Cerrar historial"
          tabIndex={-1}
        />
      )}

      {/* Sidebar Historial */}
      <div id="copilot-chat-history" ref={historyPanelRef} role="complementary" className={`absolute z-20 h-full w-72 max-w-[90%] shrink-0 flex-col rounded-[20px] border border-black/[0.08] bg-white dark:border-slate-800 dark:bg-brand-surface lg:relative ${isSidebarOpen ? 'flex' : 'hidden'} ${desktopHistoryOpen ? 'lg:flex' : 'lg:hidden'}`} aria-label="Historial de chats">
        <div className="flex items-center justify-between border-b border-black/[0.08] p-4 dark:border-slate-800">
          <button onClick={startNewChat} disabled={isLoading} className="flex min-h-11 flex-1 items-center justify-center gap-2 rounded-[12px] bg-[#0071e3] py-2.5 text-[13px] font-medium text-white transition-colors hover:bg-[#0077ed] disabled:cursor-not-allowed disabled:opacity-50 dark:bg-brand-cyan dark:text-brand-dark">
            <Plus size={16} /> Nuevo Chat
          </button>
          <button type="button" ref={mobileHistoryCloseRef} onClick={closeMobileHistory} aria-label="Cerrar historial" className="lg:hidden ml-2 p-2 text-slate-500 hover:text-slate-800 dark:hover:text-white">
            <X size={20} />
          </button>
        </div>

        {currentChatId && !readOnlyChat && (
          <div className="border-b border-black/[0.08] px-4 py-3 dark:border-slate-800">
            <p className="mb-2 text-[11px] font-medium text-[#6e6e73] dark:text-slate-400">Exportar conversación</p>
            <div className="grid grid-cols-3 gap-1.5">
              {(['pdf', 'xlsx', 'csv'] as const).map(format => (
                <button
                  key={format}
                  type="button"
                  onClick={() => downloadChatExport(format)}
                  disabled={Boolean(exportingChat) || isLoading}
                  className="inline-flex min-h-9 items-center justify-center gap-1 rounded-[9px] bg-[#f5f5f7] px-2 py-1.5 text-[11px] font-medium text-[#424245] transition-colors hover:text-[#0071e3] disabled:cursor-not-allowed disabled:opacity-50 dark:bg-slate-800 dark:text-slate-300 dark:hover:text-brand-cyan"
                >
                  {exportingChat === format ? <Loader2 size={12} className="motion-safe:animate-spin" /> : <Download size={12} />}
                  {format.toUpperCase()}
                </button>
              ))}
            </div>
          </div>
        )}

        <div className="flex-1 overflow-y-auto custom-scrollbar p-3 space-y-1">
          {isLoadingChats ? (
            <div className="flex justify-center py-8"><Loader2 className="motion-safe:animate-spin text-brand-blue dark:text-brand-cyan" size={24} /></div>
          ) : chats.length === 0 ? (
            <p className="text-center text-slate-500 text-sm py-8">No hay chats recientes</p>
          ) : (
            chats.map(chat => (
              <div key={chat.id} className={`group flex items-center rounded-[10px] pr-1 transition-colors ${currentChatId === chat.id ? 'bg-[#0071e3]/10 dark:bg-brand-cyan/10' : 'hover:bg-black/[0.03] dark:hover:bg-slate-800/50'}`}>
                <button type="button" disabled={isLoading} aria-current={currentChatId === chat.id ? 'page' : undefined} onClick={() => selectChat(chat.id)} className="flex min-h-11 min-w-0 flex-1 items-center gap-3 overflow-hidden rounded-[10px] p-2.5 text-left disabled:opacity-60">
                  <MessageSquare size={16} className={`shrink-0 ${currentChatId === chat.id ? 'text-brand-blue dark:text-brand-cyan' : 'text-slate-400 dark:text-slate-500'}`} />
                  <span className={`text-sm truncate ${currentChatId === chat.id ? 'text-brand-blue dark:text-brand-cyan font-medium' : 'text-slate-700 dark:text-slate-300'}`}>
                    {chat.titulo}
                  </span>
                  {chat.nombre_usuario && (
                    <span title={chat.nombre_usuario} className="max-w-[42%] shrink-0 truncate rounded-full bg-blue-50 px-1.5 py-0.5 text-[10px] font-semibold text-blue-800 dark:bg-brand-cyan/10 dark:text-brand-cyan">
                      {chat.nombre_usuario}
                    </span>
                  )}
                  {drafts[draftKey(chat.id)]?.text && <span className="shrink-0 text-[10px] text-slate-500 dark:text-slate-400">Borrador</span>}
                </button>
                {!chat.nombre_usuario && <div className="flex items-center lg:opacity-0 lg:group-hover:opacity-100 lg:group-focus-within:opacity-100 transition-opacity">
                  <button disabled={isLoading} onClick={(e) => handleRenameChat(e, chat)} className="p-1.5 text-slate-400 hover:text-brand-blue dark:hover:text-brand-cyan hover:bg-brand-blue/10 dark:hover:bg-brand-cyan/10 rounded-md motion-safe:transition-all" title="Renombrar chat" aria-label="Renombrar chat">
                    <Pencil size={14} />
                  </button>
                  <button disabled={isLoading} onClick={(e) => handleDeleteChat(e, chat.id)} className="p-1.5 text-slate-400 hover:text-red-500 hover:bg-red-50 dark:hover:bg-red-500/10 rounded-md motion-safe:transition-all" title="Eliminar chat" aria-label="Eliminar chat">
                    <Trash2 size={14} />
                  </button>
                </div>}
              </div>
            ))
          )}
        </div>

        {vistas.length > 0 && <details className="border-t border-slate-200 px-4 py-2 dark:border-slate-800">
          <summary className="cursor-pointer text-xs font-semibold">Vistas fijadas ({vistas.length})</summary>
          <ul className="mt-2 max-h-48 space-y-2 overflow-auto text-xs">{vistas.map(v => (
            <li key={v.id} className="rounded border border-slate-200 p-2 dark:border-slate-700">
              <p>{v.titulo}</p>
              <p className="text-slate-500">{v.filtros.map(f => `${f.nombre}: ${f.valor}`).join(' · ')}</p>
              <button type="button" disabled={isLoading || readOnlyChat} className="min-h-8 text-[#0071e3] dark:text-brand-cyan"
                onClick={() => handleSend('Actualizar vista fijada', undefined, v.refresh_message_id, undefined, undefined, { vista_fijada_id: v.id })}>Actualizar vista</button>
              <button type="button" disabled={guardandoAccion} className="ml-3 min-h-8 text-slate-500"
                onClick={() => invertirVista(String(v.refresh_message_id))}>Quitar vista fijada</button>
            </li>
          ))}</ul>
        </details>}
        {canUseBriefing && briefing && <button type="button" disabled={guardandoAccion}
          className="min-h-10 border-t border-slate-200 px-4 text-left text-xs dark:border-slate-800"
          onClick={() => alternarBriefing(!briefing.activo)}>{briefing.activo ? 'Desactivar briefing' : 'Activar briefing'}</button>}
        {access.es_admin && (
          <button type="button" onClick={descargarInformeRouter} disabled={descargandoRouter}
            className="flex min-h-11 w-full items-center gap-2 border-t border-slate-200 px-4 text-left text-xs text-slate-600 hover:bg-slate-100 disabled:opacity-50 dark:border-slate-800 dark:text-slate-300 dark:hover:bg-slate-800">
            <Download size={14} aria-hidden="true" />
            {descargandoRouter ? 'Descargando informe…' : 'Informe semanal de enrutado'}
          </button>
        )}
        {/* LibrerIA Panel en sidebar */}
        {canUseLibrary && libDocs.length > 0 && (
          <div className="border-t border-slate-200 dark:border-slate-800">
            <button
              onClick={() => setShowLibPanel(!showLibPanel)}
              className="flex min-h-11 w-full items-center justify-between px-4 py-3 text-[12px] font-medium text-[#6e6e73] transition-colors hover:bg-black/[0.03] dark:text-slate-400 dark:hover:bg-slate-800/50"
            >
              <span className="flex items-center gap-2">
                <Library size={14} />
                Docs LibrerIA
                {selectedLibDocIds.length > 0 && (
                  <span className="bg-brand-cyan text-brand-dark rounded-full px-1.5 py-0.5 text-[10px] font-bold">{selectedLibDocIds.length}</span>
                )}
              </span>
              <ChevronDown size={14} className={`motion-safe:transition-transform ${showLibPanel ? 'rotate-180' : ''}`} />
            </button>
            {showLibPanel && (
              <div className="p-3 space-y-1 max-h-48 overflow-y-auto custom-scrollbar">
                <p className="text-[11px] text-slate-400 dark:text-slate-500 mb-2">Selecciona documentos que la IA usará como referencia</p>
                {libDocs.map(doc => (
                  <label htmlFor={`libreria-document-${doc.id}`} key={doc.id} className="flex items-center gap-2 p-2 rounded-lg cursor-pointer hover:bg-slate-50 dark:hover:bg-slate-800/50 transition-colors">
                    <input
                      id={`libreria-document-${doc.id}`}
                      type="checkbox"
                      aria-label={`Usar ${doc.filename} como referencia`}
                      checked={selectedLibDocIds.includes(doc.id)}
                      onChange={() => toggleLibDoc(doc.id)}
                      className="rounded text-brand-blue dark:text-brand-cyan accent-cyan-500"
                    />
                    <div className="overflow-hidden">
                      <p className="text-xs font-medium text-slate-700 dark:text-slate-300 truncate">{doc.filename}</p>
                      <p className="text-[10px] text-slate-400">{doc.department}</p>
                    </div>
                  </label>
                ))}
              </div>
            )}
          </div>
        )}
      </div>

      {/* Main Chat Area */}
      <div className="flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden rounded-[20px] border border-black/[0.08] bg-white dark:border-slate-800 dark:bg-brand-surface">

        {/* Cabecera Desktop */}
        <div className="hidden items-center justify-between border-b border-black/[0.08] bg-[#fbfbfd] p-5 dark:border-slate-800 dark:bg-brand-dark/30 lg:flex">
          <div>
            <h1 className="flex items-center gap-3 text-[20px] font-semibold tracking-[-0.01em] text-[#1d1d1f] dark:text-white">
              <Bot className="text-brand-blue dark:text-brand-cyan" size={24} />
              AI Copilot
              <span className="flex items-center gap-1 rounded-full bg-[#0071e3]/10 px-2.5 py-1 text-[11px] font-medium text-[#0071e3] dark:bg-brand-cyan/10 dark:text-brand-cyan">
                {activeModel.icon} {activeModel.label} ({activeModel.sublabel})
              </span>
              {canUseLibrary && selectedLibDocIds.length > 0 && (
                <span className="flex items-center gap-1 text-xs font-normal px-2 py-0.5 rounded-full border bg-cyan-50 dark:bg-cyan-500/10 border-cyan-200 dark:border-cyan-500/30 text-cyan-600 dark:text-cyan-400">
                  <Library size={11} /> {selectedLibDocIds.length} doc{selectedLibDocIds.length > 1 ? 's' : ''} activo{selectedLibDocIds.length > 1 ? 's' : ''}
                </span>
              )}
            </h1>
            <p className="mt-1 text-[12px] text-[#6e6e73] dark:text-slate-400">Historial persistente de los últimos 30 días</p>
          </div>
          <div className="flex shrink-0 items-center gap-2">
            {!desktopHistoryOpen && (
              <button type="button" disabled={isLoading || isLoadingChats} onClick={startNewChat} title="Nuevo chat" aria-label="Nuevo chat" className="grid size-9 place-items-center rounded-[10px] bg-[#f5f5f7] text-brand-blue disabled:opacity-50 dark:bg-slate-800 dark:text-brand-cyan">
                <Plus size={16} aria-hidden="true" />
              </button>
            )}
            <button type="button" ref={desktopHistoryButtonRef} onClick={() => setDesktopHistoryOpen(open => !open)} aria-expanded={desktopHistoryOpen} aria-controls="copilot-chat-history" title={desktopHistoryOpen ? 'Plegar historial' : 'Mostrar historial'} className="flex min-h-9 items-center gap-2 rounded-[10px] bg-[#f5f5f7] px-3 text-[12px] font-medium text-brand-blue dark:bg-slate-800 dark:text-brand-cyan">
              <Menu size={16} aria-hidden="true" /> Historial
            </button>
            <button
              onClick={openContextModal}
              className="flex min-h-9 items-center gap-2 rounded-[10px] bg-[#f5f5f7] px-3 py-2 text-[12px] font-medium text-[#0071e3] transition-colors hover:bg-[#0071e3]/10 dark:bg-slate-800 dark:text-brand-cyan"
            >
              <BookOpen size={16} /> Cerebro del Negocio
            </button>
          </div>
        </div>

        {/* Feed de mensajes */}
        <div ref={feedRef} onScroll={syncFeedPosition} tabIndex={-1} className="min-h-0 min-w-0 flex-1 space-y-6 overflow-y-auto p-3 sm:p-5 md:p-7 custom-scrollbar" aria-label="Mensajes de la conversación">
          {!readOnlyChat && briefing?.activo && briefing.senales.length > 0 && (
            <section aria-label="Briefing de Control IA" className="rounded-xl border border-slate-200 p-4 dark:border-slate-700">
              <h2 className="text-sm font-semibold">{briefing.primera_visita ? 'Primer vistazo · últimos 7 días' : 'Desde tu última visita'}</h2>
              <ul className="mt-2 space-y-2 text-xs">{briefing.senales.map(s => (
                <li key={s.id} className="flex flex-wrap items-center justify-between gap-2 border-t border-slate-100 pt-2 dark:border-slate-800">
                  <div><p>{s.titulo} · {s.impacto_eur.toLocaleString('es-ES', { style: 'currency', currency: 'EUR' })}</p>
                    <p className="text-slate-500">{s.cita}</p></div>
                  <button type="button" disabled={isLoading} onClick={() => handleSend(`Analizar señal: ${s.titulo}`, undefined,
                    undefined, undefined, undefined, { senal_id: s.id })}
                    aria-label={`Analizar señal: ${s.titulo}`} className="min-h-9 rounded border border-slate-300 px-3 dark:border-slate-700">Analizar</button>
                </li>
              ))}</ul>
            </section>
          )}
          {isLoadingChats || isLoadingMessages ? (
            <div className="h-full flex items-center justify-center text-slate-500 dark:text-slate-400">
              <div className="flex items-center gap-3 text-sm">
                <Loader2 size={18} className="motion-safe:animate-spin text-brand-blue dark:text-brand-cyan" />
                Cargando conversación...
              </div>
            </div>
          ) : (
          messages.map(rawMessage => {
            const msg = rawMessage.id === 'greeting' ? { ...rawMessage, content: createGreetingMessage(capabilities).content } : rawMessage;
            const Explanation = msg.result && !msg.ejecucion?.resumen_determinista ? 'details' : 'div';
            const elegir = readOnlyChat ? undefined : (accion: CopilotAccion) => elegirAccion(msg.id, accion);
            return (
            <div key={msg.id} data-copilot-latest={msg.id === latestMessage?.id || undefined} tabIndex={-1} className={`flex ${msg.role === 'user' ? 'justify-end' : 'justify-start'}`}>
              <div className={`flex min-w-0 gap-4 ${msg.role === 'user'
                ? 'max-w-[90%] flex-row-reverse md:max-w-[75ch]'
                : msg.result || hasAnalyticalLayout(msg.content)
                  ? 'w-full'
                  : 'max-w-full md:max-w-[82ch] has-[.copilot-table-scroll]:w-full has-[.copilot-table-scroll]:max-w-full'}`}>

                {/* Avatar */}
                <div className="flex-shrink-0 mt-1 hidden md:block">
                  {msg.role === 'user' ? (
                    <div className="rounded-[10px] bg-[#0071e3]/10 p-2 text-[#0071e3] dark:bg-brand-cyan/10 dark:text-brand-cyan">
                      <User size={20} />
                    </div>
                  ) : (
                    <div className="rounded-[10px] bg-[#0071e3]/10 p-2 text-[#0071e3] dark:bg-brand-cyan/10 dark:text-brand-cyan">
                      <Bot size={20} />
                    </div>
                  )}
                </div>

                {/* Burbuja */}
                <div className="flex min-w-0 flex-1 flex-col gap-1">
                  <div className={`relative group rounded-[16px] p-3 leading-relaxed text-[15px] [overflow-wrap:anywhere] sm:p-5 ${
                    msg.role === 'user'
                      ? 'whitespace-pre-wrap rounded-tr-sm bg-[#0071e3] text-white'
                      : 'whitespace-normal rounded-tl-sm border border-black/[0.08] bg-white text-[#424245] dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200'
                  }`}>
                    {msg.role === 'user' ? (
                      msg.content
                    ) : (
                      <>
                        <CopyButton text={msg.content} />
                        {msg.ejecucion?.interpretacion && (
                          <div className="mb-3 flex flex-wrap items-center gap-x-3 rounded-lg border border-slate-200 px-3 py-2 text-sm dark:border-slate-600">
                            <p><strong>Interpreté:</strong> {msg.ejecucion.interpretacion}</p>
                            {!readOnlyChat && <button type="button" disabled={isLoading}
                              className="min-h-9 rounded px-2 font-medium text-[#0071e3] focus-visible:outline-2 dark:text-brand-cyan"
                              onClick={() => {
                                void registrarContratoErroneo(msg.id).catch(() => {
                                  setChatError('No se pudo registrar la valoración. Puedes reformular la pregunta igualmente.');
                                });
                                const pregunta = messages.find(item => item.role === 'user' &&
                                  item.id === String(msg.ejecucion?.pregunta_id))?.content;
                                // Conservar un borrador activo; no reenviar nada automáticamente.
                                updateDraft({ text: input.trim() ? input : pregunta ?? '', editing: true });
                                enfocarEntrada();
                              }}>No era esto</button>}
                          </div>
                        )}
                        {msg.result?.perfil === 'ejecutivo_fiscal' ? (
                          <>
                            <CopilotFiscalIntro result={msg.result} />
                            <CopilotFiscalCards result={msg.result} />
                            <CopilotResultMeta result={msg.result} elegir={elegir} deshabilitado={isLoading} />
                          </>
                        ) : (
                          <>
                            {msg.result && <CopilotResultMeta result={msg.result} elegir={elegir} deshabilitado={isLoading} />}
                            {msg.result ? <CopilotResultCards result={msg.result} /> : <CopilotMetricCards content={msg.content} />}
                          </>
                        )}
                        <CopilotChartFromMessage content={msg.content} result={msg.result} elegir={elegir} deshabilitado={isLoading} />
                        {msg.result && <CopilotResultTables result={msg.result} elegir={elegir} deshabilitado={isLoading} />}
                        {msg.result?.perfil !== 'ejecutivo_fiscal' && <Explanation className={msg.result ? 'copilot-markdown mt-4 max-w-none rounded-xl border border-slate-200 px-3 py-2 dark:border-slate-700' : 'copilot-markdown max-w-none'}>
                          {Explanation === 'details' && <summary className="cursor-pointer text-sm font-semibold">Explicación y notas del análisis</summary>}
                          <ReactMarkdown
                            remarkPlugins={[remarkGfm]}
                            rehypePlugins={[rehypeSanitize]}
                            disallowedElements={readOnlyChat ? ['img'] : undefined}
                            components={{
                              table({ children }) {
                                if (msg.result) return null; // The signed structured rows are the authoritative table.
                                return (
                                  // Make an overflowing table keyboard-scrollable without turning it into a widget.
                                  // eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex
                                  <div className="copilot-table-scroll" role="region" aria-label="Tabla de resultados" tabIndex={0}>
                                    <table>{children}</table>
                                  </div>
                                );
                              },
                              a({ children, href, ...props }) {
                                if (readOnlyChat) return <span>{children}</span>;
                                if (href?.startsWith('#prompt:')) {
                                  const promptText = decodeURIComponent(href.replace('#prompt:', ''));
                                  return (
                                    <button
                                      onClick={(e) => { e.preventDefault(); handleSend(promptText); }}
                                      disabled={isLoading}
                                      className="mr-2 mt-2 inline-flex min-h-9 items-center rounded-[10px] bg-[#0071e3]/10 px-3 py-2 text-left text-[13px] font-medium text-[#0071e3] transition-colors hover:bg-[#0071e3]/15 disabled:opacity-50 dark:bg-brand-cyan/10 dark:text-brand-cyan"
                                    >
                                      {children}
                                    </button>
                                  );
                                }
                                return <a {...props} href={href} target="_blank" rel="noopener noreferrer" className="text-brand-blue dark:text-brand-cyan hover:underline">{children}</a>;
                              },
                              code(props) {
                                const { children, className, ...rest } = props;
                                const match = /language-(\w+)/.exec(className || '');
                                const isInline = !match;
                                return isInline
                                  ? <code className={className} {...rest}>{children}</code>
                                  : <pre className={className}><code {...rest}>{children}</code></pre>;
                              }
                            }}
                          >
                            {cleanCopilotContent(msg.content)}
                          </ReactMarkdown>
                        </Explanation>}
                          {!readOnlyChat && !!msg.aclaracion?.opciones.length && (
                            <div className="mt-3 flex flex-wrap gap-2" role="group" aria-label="Opciones de aclaración">
                              {msg.aclaracion.opciones.map((opcion, i) => (
                                <button key={i} type="button" disabled={isLoading}
                                  onClick={() => handleSend(opcion.pregunta, undefined, undefined, opcion.indice === undefined ? undefined :
                                    { aclaracion_message_id: Number(msg.id), aclaracion_indice: opcion.indice })}
                                  className="min-h-10 rounded-lg border border-slate-300 px-3 text-sm hover:bg-slate-100 disabled:opacity-50 dark:border-slate-600 dark:hover:bg-slate-700">
                                  {opcion.etiqueta}
                                </button>
                              ))}
                            </div>
                          )}
                          {!readOnlyChat && (msg.result?.interaccion?.sugerencias.length ? (
                            <div className="mt-3 flex flex-wrap gap-2" role="group" aria-label="Sugerencias basadas en resultados">
                              {msg.result.interaccion.sugerencias.map(accion => (
                                <button key={accion.id} type="button" disabled={isLoading} onClick={() => elegirAccion(msg.id, accion)}
                                  className="min-h-9 rounded-full border border-blue-200 px-3 text-xs dark:border-slate-600">{accion.etiqueta}</button>
                              ))}
                            </div>
                          ) : <CopilotFollowups content={msg.content} onSelect={handleSend} disabled={isLoading} />)}
                          {!readOnlyChat && msg.result?.interaccion?.fijable && (
                            <button type="button" disabled={guardandoAccion} onClick={() => invertirVista(msg.id)}
                              aria-pressed={vistas.some(v => v.refresh_message_id === Number(msg.id))}
                              className="mt-2 min-h-9 rounded border border-slate-300 px-3 text-xs dark:border-slate-600">
                              {vistas.some(v => v.refresh_message_id === Number(msg.id)) ? 'Quitar vista fijada' : 'Fijar respuesta'}
                            </button>
                          )}
                          {msg.ejecucion && (
                            <div className="mt-3 flex flex-wrap items-center gap-2 text-xs text-slate-500 dark:text-slate-400">
                              <span>Perfil: {MODEL_OPTIONS.find(opt => opt.value === msg.ejecucion?.perfil)?.label}</span>
                              {!readOnlyChat && msg.ejecucion.reintentos.map(perfil => (
                                <button key={perfil} type="button" disabled={isLoading}
                                  onClick={() => handleSend(perfil === 'sol' ? 'Repetir con análisis profundo' : 'Reintentar con Terra',
                                    undefined, Number(msg.id), undefined, perfil)}
                                  className="min-h-8 rounded px-2 underline underline-offset-2 hover:text-[#0071e3] disabled:opacity-50">
                                  {perfil === 'sol' ? 'Repetir con análisis profundo' : 'Reintentar con Terra'}
                                </button>
                              ))}
                            </div>
                          )}
                          {!readOnlyChat && msg.opinion && <OpinionRespuesta id={msg.id} inicial={msg.opinion} />}
                          {!readOnlyChat && msg.inicioEnvio !== undefined && tieneTarjetas(msg) &&
                            <MedirPrimeraTarjeta id={msg.id} inicio={msg.inicioEnvio} />}
                          {!readOnlyChat && (msg.result ? (
                            <div className="mt-4 border-t border-slate-200 pt-4 dark:border-slate-700">
                              <p className="mb-2 text-xs font-medium text-slate-600 dark:text-slate-300">Descargar este resultado guardado</p>
                              <div className="flex flex-wrap gap-2">
                                {(['xlsx', 'pdf', 'csv'] as const).map(format => (
                                  <button key={format} type="button" aria-label={`Descargar resultado en ${format === 'xlsx' ? 'Excel' : format.toUpperCase()}`} onClick={() => downloadExport(msg.id, format, true)} disabled={Boolean(exportingMessage)} className="inline-flex min-h-10 items-center gap-2 rounded-lg border border-slate-200 px-3 text-sm disabled:opacity-50 dark:border-slate-600">
                                    {exportingMessage === `${msg.id}-${format}` ? <Loader2 size={15} className="motion-safe:animate-spin" /> : <Download size={15} aria-hidden="true" />}
                                    {format === 'xlsx' ? 'Excel' : format.toUpperCase()}
                                  </button>
                                ))}
                                {msg.result.actualizable && (
                                  <button type="button" onClick={() => handleSend('Actualizar con los últimos datos', undefined, Number(msg.id))} disabled={isLoading} className="inline-flex min-h-10 items-center gap-2 rounded-lg bg-[#0071e3] px-3 text-sm font-medium text-white disabled:opacity-50 dark:bg-brand-cyan dark:text-brand-dark">
                                    <RotateCcw size={15} aria-hidden="true" /> Actualizar con los últimos datos
                                  </button>
                                )}
                              </div>
                              <p className="mt-2 text-xs text-slate-600 dark:text-slate-400">Descargar no vuelve a consultar la base de datos. Actualizar crea una respuesta nueva y conserva esta.</p>
                            </div>
                          ) : (hasCopilotExport(msg.content) || hasCopilotReport(msg.content)) && (
                            <div className="mt-4 flex flex-wrap gap-3 border-t border-black/[0.08] pt-4 dark:border-slate-700/50">
                              {hasCopilotExport(msg.content) && !hasCopilotReport(msg.content) && (
                                <p className="basis-full text-xs text-slate-600 dark:text-slate-400">Esta respuesta antigua no conserva una copia de los datos. Solo se puede descargar si su consulta pertenece al catálogo aprobado. Las cifras pueden diferir de lo mostrado.</p>
                              )}
                              {Number.isInteger(Number(msg.id)) && (
                                <button type="button" disabled={isLoading || readOnlyChat} className="min-h-10 rounded-[10px] px-4 py-2 text-[13px] text-[#0071e3] dark:text-brand-cyan"
                                  onClick={() => handleSend('Regenerar con datos actuales', undefined, Number(msg.id))}>
                                  Regenerar con datos actuales
                                </button>
                              )}
                              {hasCopilotExport(msg.content) && (
                                <button onClick={() => downloadExport(msg.id, 'csv')} disabled={Boolean(exportingMessage)} className="inline-flex min-h-10 items-center gap-2 rounded-[10px] bg-[#f5f5f7] px-4 py-2 text-[13px] font-medium text-[#424245] transition-colors hover:text-[#0071e3] disabled:opacity-50 dark:bg-slate-700 dark:text-slate-300">
                                  {exportingMessage === `${msg.id}-csv` ? <Loader2 size={16} className="motion-safe:animate-spin" /> : <Download size={16} />} Descargar CSV
                                </button>
                              )}
                              <button onClick={() => downloadExport(msg.id, 'xlsx')} disabled={Boolean(exportingMessage)} className="inline-flex min-h-10 items-center gap-2 rounded-[10px] bg-[#0071e3] px-4 py-2 text-[13px] font-medium text-white transition-colors hover:bg-[#0077ed] disabled:opacity-50">
                                {exportingMessage === `${msg.id}-xlsx` ? <Loader2 size={16} className="motion-safe:animate-spin" /> : <Download size={16} />} {hasCopilotReport(msg.content) ? 'Descargar informe Excel' : 'Descargar Excel (.xlsx)'}
                              </button>
                              {hasCopilotReport(msg.content) && (
                                <button onClick={() => downloadExport(msg.id, 'pdf')} disabled={Boolean(exportingMessage)} className="inline-flex min-h-10 items-center gap-2 rounded-[10px] bg-[#f5f5f7] px-4 py-2 text-[13px] font-medium text-[#424245] transition-colors hover:text-[#0071e3] disabled:opacity-50 dark:bg-slate-700 dark:text-slate-300">
                                  {exportingMessage === `${msg.id}-pdf` ? <Loader2 size={16} className="motion-safe:animate-spin" /> : <FileText size={16} />} Descargar informe PDF
                                </button>
                              )}
                            </div>
                          ))}
                      </>
                    )}
                  </div>
                  {msg.timestamp && (
                    <span className={`text-[10px] text-slate-400 dark:text-slate-600 px-1 ${msg.role === 'user' ? 'text-right' : 'text-left'}`}>
                      {msg.timestamp}
                    </span>
                  )}
                  {msg.role === 'user' && !readOnlyChat && (
                    <>
                    {msg.turn && msg.turn.request_id !== sendingRequestId && (
                      <p className="rounded-lg bg-amber-50 p-2.5 text-xs text-amber-900 dark:bg-amber-500/10 dark:text-amber-200" role={msg.failure ? 'alert' : undefined}>
                        {msg.failure || 'Pregunta guardada, aún sin respuesta. Puedes reintentar este envío.'}
                      </p>
                    )}
                    <div className="flex justify-end gap-1" role="group" aria-label="Acciones de la pregunta">
                      <button
                        type="button"
                        onClick={() => msg.turn ? handleSend(undefined, msg) : handleSend(msg.content)}
                        disabled={isLoading}
                        title={msg.turn ? 'Reintentar el mismo envío' : 'Volver a ejecutar como una consulta nueva'}
                        aria-label={msg.turn ? 'Reintentar envío' : 'Volver a ejecutar la consulta'}
                        className="rounded-lg p-2 text-slate-500 transition-colors hover:bg-black/5 hover:text-[#0071e3] focus-visible:outline-2 focus-visible:outline-[#0071e3] disabled:opacity-40 dark:text-slate-400 dark:hover:bg-white/5 dark:hover:text-brand-cyan"
                      >
                        <RotateCcw size={15} aria-hidden="true" />
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          if (input.trim() && input !== msg.content && !window.confirm('¿Sustituir el borrador actual por esta pregunta?')) return;
                          updateDraft({ text: msg.content, editing: true });
                          enfocarEntrada();
                        }}
                        disabled={isLoading}
                        title="Editar una copia de esta pregunta antes de enviarla"
                        aria-label="Editar pregunta"
                        className="rounded-lg p-2 text-slate-500 transition-colors hover:bg-black/5 hover:text-[#0071e3] focus-visible:outline-2 focus-visible:outline-[#0071e3] disabled:opacity-40 dark:text-slate-400 dark:hover:bg-white/5 dark:hover:text-brand-cyan"
                      >
                        <Pencil size={15} aria-hidden="true" />
                      </button>
                    </div>
                    </>
                  )}
                </div>
              </div>
            </div>
          ); }))}

          {isLoading && <ThinkingIndicator avance={avance} tarjetaPintada={tarjetaPintada} anclarTarjeta={anclarTarjeta} />}
          {readOnlyChat && !isLoadingChats && !isLoadingMessages && !chatError && messages.length === 0 && (
            <p className="py-6 text-center text-sm text-slate-500">Esta conversación aún no tiene mensajes.</p>
          )}

          {/* Chips de sugerencias */}
          {showSuggestions && !isLoading && !readOnlyChat && (
            <div className="flex flex-wrap gap-2 py-2">
              {suggestions.map((s) => (
                <button
                  key={s.label}
                  onClick={() => handleSend(s.prompt)}
                  className="min-h-9 rounded-[10px] bg-[#f5f5f7] px-3 py-1.5 text-[12px] font-medium text-[#424245] transition-colors hover:bg-[#0071e3]/10 hover:text-[#0071e3] dark:bg-slate-800/60 dark:text-slate-300 dark:hover:bg-brand-cyan/10 dark:hover:text-brand-cyan"
                >
                  {s.label}
                </button>
              ))}
            </div>
          )}

        </div>

        {/* Controles y Caja de Input */}
        <div className="relative shrink-0 border-t border-black/[0.08] bg-[#fbfbfd] p-3 sm:p-5 dark:border-slate-800 dark:bg-brand-dark/50">
          {showJumpToLatest && !isLoadingChats && !isLoadingMessages && (
            <button type="button" onClick={() => jumpToLatest(true)} className="absolute right-5 bottom-full z-10 mb-2 inline-flex min-h-9 items-center gap-2 rounded-full border border-slate-200 bg-white px-3 text-xs font-medium text-slate-700 shadow-sm dark:border-slate-600 dark:bg-slate-800 dark:text-slate-100">
              <ChevronDown size={15} aria-hidden="true" className={!isLoading ? 'hidden' : ''} />
              {isLoading || latestMessage?.role === 'user' ? 'Ir al último mensaje' : 'Ver última respuesta'}
            </button>
          )}

          {chatError && (
            <div className="mb-3 flex items-start gap-3 rounded-lg border border-red-200 bg-red-50 px-3 py-2.5 text-xs text-red-700 dark:border-red-500/30 dark:bg-red-500/10 dark:text-red-300" role="alert">
              <AlertCircle size={16} className="mt-0.5 shrink-0" />
              <div className="min-w-0 flex-1">
                <p>{chatError}</p>
              </div>
              <button onClick={() => setChatError(null)} className="shrink-0 rounded p-1 hover:bg-red-100 dark:hover:bg-red-500/20" title="Cerrar aviso" aria-label="Cerrar aviso">
                <X size={14} />
              </button>
            </div>
          )}

          {readOnlyChat ? (
            <p className="text-sm text-slate-600 dark:text-slate-300">
              Conversación de <strong>{viewedOwner}</strong> · Solo lectura
            </p>
          ) : <>
          {/* Selector de modelo */}
          <div className="mb-3 flex flex-wrap items-center gap-3 px-1">
            <span className="shrink-0 text-[12px] font-medium text-[#6e6e73] dark:text-slate-400">Motor IA</span>
            <div className="flex max-w-full gap-1 overflow-x-auto rounded-[10px] bg-[#e8e8ed] p-1 dark:bg-slate-800">
              {MODEL_OPTIONS.map(opt => (
                <button
                  key={opt.value}
                  onClick={() => setModelPreference(opt.value)}
                  aria-pressed={modelPreference === opt.value}
                  title={opt.desc}
                  className={`flex min-h-8 items-center gap-1.5 rounded-[8px] px-3 py-1.5 text-[12px] font-medium motion-safe:transition-all ${
                    modelPreference === opt.value
                      ? 'bg-white text-[#0071e3] shadow-[0_1px_2px_rgba(0,0,0,0.1)] dark:bg-slate-700 dark:text-brand-cyan'
                      : 'text-[#6e6e73] hover:text-[#1d1d1f] dark:text-slate-400 dark:hover:text-slate-300'
                  }`}
                >
                  {opt.icon} {opt.label}
                  <span className="hidden sm:inline text-[10px] opacity-60">({opt.sublabel})</span>
                </button>
              ))}
            </div>
          </div>

          {isEditingPrompt && (
            <div className="mb-2 flex items-center justify-between gap-2 text-xs text-slate-500 dark:text-slate-400" role="status">
              <span>Editando una copia · Se enviará como pregunta nueva sin borrar el historial.</span>
              <button type="button" onClick={() => updateDraft(EMPTY_DRAFT)} title="Cancelar edición" aria-label="Cancelar edición" className="rounded-lg p-2 hover:bg-black/5 dark:hover:bg-white/5">
                <X size={14} aria-hidden="true" />
              </button>
            </div>
          )}
          <div className="relative flex items-end">
            <textarea
              ref={inputRef}
              value={input}
              onChange={(e) => updateDraft({ text: e.target.value })}
              onKeyDown={handleKeyDown}
              aria-busy={isLoading}
              placeholder="Pregunta por ventas, inventario, alertas o ABCXYZ..."
              aria-label="Pregunta al AI Copilot"
              maxLength={2000}
              rows={2}
              className="min-h-[76px] w-full max-h-40 resize-none overflow-y-auto rounded-[12px] border border-black/[0.12] bg-white py-3 pl-4 pr-14 text-[15px] text-[#1d1d1f] placeholder:text-[#86868b] transition-colors focus:border-[#0071e3] dark:border-slate-700 dark:bg-slate-900 dark:text-white dark:focus:border-brand-cyan"
            />
            <button
              onClick={() => handleSend()}
              disabled={isLoading || isLoadingChats || isLoadingMessages || !input.trim()}
              title="Enviar pregunta"
              aria-label="Enviar pregunta"
              className="absolute bottom-3 right-3 rounded-[10px] bg-[#0071e3] p-2.5 text-white transition-colors hover:bg-[#0077ed] disabled:cursor-not-allowed disabled:opacity-50 dark:bg-brand-cyan dark:text-brand-dark"
            >
              {isLoading ? <Loader2 size={20} className="motion-safe:animate-spin" /> : <Send size={20} />}
            </button>
          </div>
          <p className="text-center text-slate-500 text-[10px] md:text-xs mt-2">
            Enter para enviar · Shift + Enter para una nueva línea · Respuestas en español
          </p>
          </>}
        </div>
      </div>

      {/* Modal de Cerebro del Negocio */}
      {isContextModalOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4 backdrop-blur-sm">
          <div className="flex w-full max-w-2xl flex-col overflow-hidden rounded-[24px] bg-white shadow-[0_16px_48px_rgba(0,0,0,0.18)] dark:bg-[#1c1c1e]">
            <div className="flex items-center justify-between border-b border-black/[0.08] bg-[#fbfbfd] p-6 dark:border-white/[0.1] dark:bg-[#2c2c2e]">
              <div className="flex items-center gap-3">
                <div className="rounded-[10px] bg-[#0071e3]/10 p-2 text-[#0071e3] dark:bg-[#0a84ff]/15 dark:text-[#64d2ff]">
                  <BookOpen size={20} />
                </div>
                <div>
                  <h2 className="text-[20px] font-semibold tracking-[-0.02em] text-[#1d1d1f] dark:text-white">Cerebro del negocio</h2>
                  <p className="text-[13px] text-[#6e6e73] dark:text-slate-400">Contexto e instrucciones globales para la IA</p>
                </div>
              </div>
              <button onClick={() => setIsContextModalOpen(false)} aria-label="Cerrar contexto" className="rounded-full bg-[#e8e8ed] p-2 text-[#6e6e73] transition-colors hover:text-[#1d1d1f] dark:bg-slate-700 dark:text-slate-300 dark:hover:text-white">
                <X size={20} />
              </button>
            </div>

            <div className="flex-1 p-6">
              <div className="flex justify-between items-end mb-4">
                <div>
                  <p className="text-[15px] text-[#424245] dark:text-slate-200">Redacta las reglas de tu empresa o adjunta un documento.</p>
                  <p className="mt-1 text-[12px] text-[#86868b]">
                    {businessContext.length} caracteres · El Copilot leerá este texto en cada consulta
                  </p>
                </div>
                <div>
                  <input type="file" ref={fileInputRef} className="hidden" accept=".txt,.csv,.pdf,.docx" onChange={handleFileUpload} />
                  <button
                    onClick={() => fileInputRef.current?.click()}
                    disabled={!businessContextReady || isLoadingContext || isUploading || isSavingContext}
                    className="flex min-h-9 items-center gap-2 rounded-[10px] bg-[#f5f5f7] px-3 py-1.5 text-[13px] font-medium text-[#424245] transition-colors hover:text-[#0071e3] disabled:opacity-50 dark:bg-slate-700 dark:text-slate-200"
                  >
                    {isUploading ? <Loader2 size={14} className="motion-safe:animate-spin" /> : <Paperclip size={14} />}
                    {isUploading ? 'Procesando...' : 'Adjuntar Documento'}
                  </button>
                </div>
              </div>
              {uploadError && (
                <div className="mb-3 flex items-center gap-2 rounded-[10px] border border-red-200 bg-red-50 px-3 py-2 text-[13px] text-red-600 dark:border-red-500/30 dark:bg-red-500/10 dark:text-red-400">
                  <AlertCircle size={14} /> {uploadError}
                </div>
              )}
              {contextSaveError && (
                <div className="mb-3 px-3 py-2 bg-red-50 dark:bg-red-500/10 border border-red-200 dark:border-red-500/30 text-red-600 dark:text-red-400 text-xs rounded-lg flex items-center gap-2" role="alert">
                  <AlertCircle size={14} /> {contextSaveError}
                  {!businessContextReady && <button type="button" onClick={openContextModal} className="ml-auto shrink-0 underline">Volver a cargar</button>}
                </div>
              )}
              <textarea
                value={businessContext}
                disabled={!businessContextReady || isLoadingContext}
                aria-label="Contexto del negocio"
                onChange={(e) => setBusinessContext(e.target.value)}
                placeholder={isLoadingContext ? 'Cargando el contexto del negocio…' : 'Ejemplo: La familia Portátiles es estratégica.'}
                className="h-64 w-full resize-none rounded-[12px] border border-black/[0.12] bg-[#fbfbfd] p-4 text-[14px] text-[#1d1d1f] placeholder:text-[#86868b] dark:border-slate-700 dark:bg-slate-900 dark:text-slate-200"
              />
            </div>

            <div className="flex justify-end gap-3 border-t border-black/[0.08] bg-[#fbfbfd] p-5 dark:border-white/[0.1] dark:bg-[#2c2c2e]">
              <button onClick={() => setIsContextModalOpen(false)} className="min-h-10 rounded-[10px] px-4 text-[14px] font-medium text-[#424245] transition-colors hover:bg-[#e8e8ed] dark:text-slate-300 dark:hover:bg-slate-700" disabled={isSavingContext}>
                Cancelar
              </button>
              <button
                onClick={handleSaveContext}
                disabled={!businessContextReady || isLoadingContext || isUploading || isSavingContext}
                className="flex min-h-10 items-center gap-2 rounded-[10px] bg-[#0071e3] px-5 text-[14px] font-medium text-white transition-colors hover:bg-[#0077ed] disabled:opacity-70 dark:bg-[#0a84ff]"
              >
                {isSavingContext ? <Loader2 size={16} className="motion-safe:animate-spin" /> : <Save size={16} />}
                {isSavingContext ? 'Guardando...' : 'Guardar Contexto'}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
