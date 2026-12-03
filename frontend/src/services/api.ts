import axios from 'axios';
import { supabase } from '../lib/supabase';

export interface ProductMetrics {
  producto_id: number;
  fecha: string;
  nombre_art: string;
  cod_art: string;
  pn: string;
  ean: string;
  costo_unit: number;
  peso: number;
  familia: string;
  marca: string;
  product_manager?: string;
  seccion?: string;
  precio_unit: number;
  unidades: number;
  valor_inv: number;
  inventario_disponible: boolean;
  unidades_venta_60d: number;
  ventas_60d: number;
  unidades_venta_90d: number;
  ventas_90d: number;
  abc: string;
  xyz: string;
  cv: number;
  matriz_abc: string;
  ads: number;
  dias_cobertura: number;
  riesgos_categorizados: string[];
}

export interface InventoryAnalyticsResponse {
  data: ProductMetrics[];
  total_records: number;
  total_pages: number;
  current_page: number;
}

export interface DashboardKPIsResponse {
  total_skus: number;
  volumen_total: number;
  costo_promedio: number;
  familia_top: string;
  valor_total_inventario: number;
  total_alertas_criticas: number;
  salud_stock_clase_a: number;
  abc_data: {name: string, value: number}[];
  family_data: {name: string, value: number}[];
}

export type DashboardPeriod = 'fytd' | '90d' | '30d';
export type DashboardBreakdownDimension = 'comercial' | 'cliente' | 'familia' | 'marca' | 'seccion';
export interface DashboardFilters {
  familia?: string;
  marca?: string;
  familia_marca?: string;
  seccion?: string;
}

export interface DashboardExecutiveResponse {
  ready: boolean;
  message?: string;
  period: DashboardPeriod;
  familia: string | null;
  filtros: {
    seleccion: Record<'familia' | 'marca' | 'familia_marca' | 'seccion', string | null>;
    opciones: { familias: string[]; marcas: string[]; familias_marca: string[]; secciones: string[] };
  };
  periodo_actual: { inicio: string; fin: string };
  periodo_comparable: { inicio: string; fin: string };
  cobertura: {
    ventas_desde: string;
    ventas_hasta: string;
    inventario_desde: string | null;
    inventario_hasta: string | null;
  };
  calidad: {
    comparable_completo: boolean;
    aviso_comparable: string | null;
  };
  actual: {
    ventas_eur: number;
    unidades: number;
    margen_eur: number;
    margen_pct: number | null;
    mgd_eur: number;
    mgd_pct: number | null;
    skus_con_venta: number;
    clientes_con_venta: number;
  };
  anterior: DashboardExecutiveResponse['actual'];
  variacion: {
    ventas_pct: number | null;
    ventas_eur: number;
    unidades_pct: number | null;
    margen_pct: number | null;
    mgd_pct: number | null;
    mgd_eur: number;
  };
  inventario: {
    fecha: string | null;
    valor_eur: number;
    unidades: number;
    skus: number;
    clase_a_total: number;
    clase_a_sin_stock: number;
    capital_sin_ventas_90d_eur: number;
    capital_clase_c_eur: number;
  };
  serie_mensual: {
    mes: string;
    mes_anterior: string;
    cobertura_inicio: string;
    cobertura_fin: string;
    parcial: boolean;
    ventas_eur: number;
    ventas_anterior_eur: number;
    variacion_eur: number;
    variacion_pct: number | null;
    mgd_eur: number;
    mgd_anterior_eur: number;
  }[];
  impulsores_familia: {
    familia: string;
    actual_eur: number;
    anterior_eur: number;
    variacion_eur: number;
    variacion_pct: number | null;
  }[];
  cuadrantes: { cuadrante: string; skus: number; inventario_eur: number; ventas_90d_eur: number }[];
  desglose: {
    dimension: DashboardBreakdownDimension;
    etiqueta: string;
    resumen: {
      mayor_facturacion: DashboardBreakdownRow | null;
      mayor_crecimiento: DashboardBreakdownRow | null;
      mayor_caida: DashboardBreakdownRow | null;
    };
    filas: DashboardBreakdownRow[];
  };
  familias: string[];
}

export interface DashboardBreakdownRow {
  entidad_id: string;
  entidad: string;
  ventas_eur: number;
  ventas_anterior_eur: number;
  variacion_eur: number;
  variacion_pct: number | null;
  peso_pct: number;
  unidades: number;
  margen_eur: number;
  margen_pct: number | null;
  mgd_eur: number;
  skus: number;
}

export interface SalesExplorerRow {
  fecha: string;
  sku: string;
  articulo: string;
  familia: string;
  marca: string;
  seccion: string;
  product_manager: string;
  cliente_pk: string;
  cliente: string;
  tipo_cliente: string;
  comercial_cliente: string;
  kd: string;
  comercial_factura: string;
  ventas_eur: number;
  unidades: number;
  margen_eur: number;
  mgd_eur: number;
}

export interface SalesExplorerResponse {
  rows: SalesExplorerRow[];
  total_records: number;
  page: number;
  total_pages: number;
  totals: { ventas_eur: number; unidades: number; margen_eur: number; margen_pct: number | null; mgd_eur: number; mgd_pct: number; skus: number; clientes: number };
}

export interface SalesExplorerOptions {
  familias: string[];
  marcas: string[];
  secciones: string[];
  product_managers: string[];
  tipos_cliente: string[];
  kd: string[];
  comerciales_cliente: string[];
  comerciales_factura: string[];
  fecha_min: string | null;
  fecha_max: string | null;
}

export interface SalesExplorerFilters {
  fecha_desde?: string;
  fecha_hasta?: string;
  busqueda?: string;
  familia?: string;
  marca?: string;
  seccion?: string;
  product_manager?: string;
  tipo_cliente?: string;
  kd?: string;
  comercial_cliente?: string;
  comercial_factura?: string;
}

export const getSalesExplorer = async (page = 1, filters: SalesExplorerFilters = {}, sort = 'fecha_desc'): Promise<SalesExplorerResponse> => {
  const params: Record<string, string | number> = { page, limit: 50, sort };
  Object.entries(filters).forEach(([key, value]) => { if (value) params[key] = value; });
  const response = await api.get('/analytics/sales-explorer', { params });
  return response.data;
};

export const getSalesExplorerOptions = async (): Promise<SalesExplorerOptions> => {
  const response = await api.get('/analytics/sales-explorer/options');
  return response.data;
};

export interface AIInsight {
  icono: string;
  titulo: string;
  sugerencia: string;
  tipo: string;
}

export interface LibreriaDocument {
  id: number;
  filename: string;
  department: string;
  upload_date: string;
}

export interface LibreriaChatResponse {
  answer: string;
  context_docs: number;
}

export interface ProductHistoryDaily {
  fecha: string;
  ventas_eur: number;
  inventario_eur: number | null;
}

export interface ProductHistoryResponse {
  producto_id: number;
  nombre: string;
  historico: ProductHistoryDaily[];
}

export type DataImportDataset = 'products' | 'inventory' | 'sales';

export interface DataImportError {
  line: number;
  message: string;
}

export interface DataImportValidation {
  dataset: DataImportDataset;
  valid: boolean;
  rows_total: number;
  rows_valid: number;
  rows_invalid: number;
  encoding: string;
  delimiter: string;
  columns: string[];
  unknown_columns: string[];
  ignored_powerbi_rows?: number;
  errors: DataImportError[];
  warnings: DataImportError[];
  date_min?: string;
  date_max?: string;
}

export interface DataImportStatus {
  analitica_compartida?: {
    estado: 'no_instalada' | 'sin_inicializar' | 'pendiente' | 'actualizada';
    fuente: string;
    revision_origen?: number;
    revision_calculada?: number;
    calculada_en?: string | null;
    desde?: string | null;
    hasta?: string | null;
    fechas_pendientes?: number;
    advertencia?: string;
  };
  products: number;
  clients: number;
  inventory_records: number;
  inventory_history_records: number;
  inventory_date_min: string | null;
  inventory_date_max: string | null;
  sales_records: number;
  sales_date_min: string | null;
  sales_date_max: string | null;
}

export interface DataImportResult {
  success: boolean;
  dataset: DataImportDataset;
  rows_received: number;
  records_affected: number;
  created: number;
  updated: number;
  products_created: number;
  products_updated: number;
  clients_created: number;
  clients_updated: number;
  replace_existing: boolean;
}

type UploadProgressHandler = (percentage: number) => void;

const reportUploadProgress = (loaded: number, total: number | undefined, onProgress?: UploadProgressHandler) => {
  if (!onProgress || !total) return;
  onProgress(Math.min(100, Math.round((loaded / total) * 100)));
};

export const getDataImportStatus = async (): Promise<DataImportStatus> => {
  const response = await api.get('/data-import/status');
  return response.data;
};

export const validateDataImport = async (
  dataset: DataImportDataset,
  file: File,
  onProgress?: UploadProgressHandler,
): Promise<DataImportValidation> => {
  const formData = new FormData();
  formData.append('dataset', dataset);
  formData.append('file', file);
  const response = await api.post('/data-import/validate', formData, {
    headers: { 'Content-Type': 'multipart/form-data' },
    onUploadProgress: event => reportUploadProgress(event.loaded, event.total, onProgress),
  });
  return response.data;
};

export const loadDataImport = async (
  dataset: DataImportDataset,
  file: File,
  replaceExisting: boolean,
  onProgress?: UploadProgressHandler,
  refreshMetrics = true,
): Promise<DataImportResult> => {
  const formData = new FormData();
  formData.append('dataset', dataset);
  formData.append('file', file);
  formData.append('replace_existing', String(replaceExisting));
  formData.append('sales_mode', 'upsert_keys');
  formData.append('refresh_metrics', String(refreshMetrics));
  const response = await api.post('/data-import/load', formData, {
    headers: { 'Content-Type': 'multipart/form-data' },
    onUploadProgress: event => reportUploadProgress(event.loaded, event.total, onProgress),
  });
  return response.data;
};

export const refreshDataImportMetrics = async (): Promise<void> => {
  await api.post('/data-import/refresh-metrics');
};

export const downloadDataImportTemplate = async (dataset: DataImportDataset): Promise<void> => {
  const response = await api.get(`/data-import/template/${dataset}`, { responseType: 'blob' });
  const url = window.URL.createObjectURL(new Blob([response.data], { type: 'text/csv;charset=utf-8' }));
  const link = document.createElement('a');
  link.href = url;
  link.download = dataset === 'sales'
    ? 'fivemin_ventas.csv'
    : dataset === 'inventory'
      ? 'fivemin_inventario.csv'
      : `plantilla_${dataset}.csv`;
  document.body.appendChild(link);
  link.click();
  link.remove();
  window.URL.revokeObjectURL(url);
};

export const uploadLibreriaDocument = async (file: File, department: string) => {
  const formData = new FormData();
  formData.append('file', file);
  formData.append('department', department);
  const response = await api.post<LibreriaDocument>('/libreria/upload', formData, {
    headers: {
      'Content-Type': 'multipart/form-data',
    }
  });
  return response.data;
};

export const getLibreriaDocuments = async () => {
  const response = await api.get<LibreriaDocument[]>('/libreria/documents');
  return response.data;
};

export const deleteLibreriaDocument = async (docId: number) => {
  const response = await api.delete(`/libreria/documents/${docId}`);
  return response.data;
};

export const askLibreria = async (question: string, department_filter?: string) => {
  const response = await api.post<LibreriaChatResponse>('/libreria/ask', {
    question,
    department_filter: department_filter || 'all'
  });
  return response.data;
};

export const api = axios.create({
  baseURL: import.meta.env.VITE_API_URL || (import.meta.env.PROD ? 'https://fivemin-7hq5.onrender.com/api/v1' : 'http://localhost:8080/api/v1'),
});

api.interceptors.request.use(async (config) => {
  const { data: { session } } = await supabase.auth.getSession();
  if (session?.access_token) {
    config.headers.Authorization = `Bearer ${session.access_token}`;
  }
  return config;
});

api.interceptors.response.use(
  (response) => response,
  async (error) => {
    if (error.response && error.response.status === 401 && error.config?.url !== '/access/me') {
      await supabase.auth.signOut();
      window.location.href = '/login';
    }
    return Promise.reject(error);
  }
);

export const getInventoryAbc = async (
  page: number = 1, 
  limit: number = 50,
  search?: string,
  matriz_abc?: string,
  stock_out_risk?: boolean
): Promise<InventoryAnalyticsResponse> => {
  const params: Record<string, string | number | boolean> = { page, limit };
  if (search) params.search = search;
  if (matriz_abc) params.matriz_abc = matriz_abc;
  if (stock_out_risk !== undefined) params.stock_out_risk = stock_out_risk;

  const response = await api.get('/analytics/inventory-abc', { params });
  return response.data;
};

export const getDashboardKpis = async (abcClass: string = 'all', familia: string = 'all'): Promise<DashboardKPIsResponse> => {
  const params: Record<string, string> = {};
  if (abcClass !== 'all') params.abc_class = abcClass;
  if (familia !== 'all') params.familia = familia;
  const response = await api.get('/analytics/dashboard-kpis', { params });
  return response.data;
};

export const getAiInsights = async (abcClass: string = 'all', familia: string = 'all'): Promise<AIInsight[]> => {
  const params: Record<string, string> = {};
  if (abcClass !== 'all') params.abc_class = abcClass;
  if (familia !== 'all') params.familia = familia;
  const response = await api.get('/analytics/insights', { params });
  return response.data;
};

// --- Copilot API ---

export interface CopilotChat {
  id: number;
  titulo: string;
  actualizado_en: string;
  nombre_usuario?: string;
}

export interface CopilotMessage {
  ejecucion?: CopilotExecution;
  aclaracion?: CopilotClarification;
  opinion?: CopilotOpinion;
  id: number;
  role: 'user' | 'assistant';
  content: string;
  creado_en: string;
  request_id?: string;
  pending_turn?: CopilotPendingTurn;
  resultado?: CopilotResultView;
}

export type CopilotOpinion = {
  valor: 'bien' | 'mal' | null;
  motivo: 'util' | 'no_respondio' | 'cifra' | 'periodo' | 'otro' | null;
};

export async function guardarOpinionCopilot(id: string, opinion: CopilotOpinion) {
  await api.put(`/copilot/chat/message/${id}/opinion`, opinion);
}

export async function registrarPrimeraTarjeta(id: string, milisegundos: number) {
  await api.put(`/copilot/chat/message/${id}/primera-tarjeta`, { milisegundos });
}

export async function registrarContratoErroneo(id: string) {
  await api.put(`/copilot/chat/message/${id}/contrato-erroneo`);
}

export type CopilotStreamEvent =
  | { tipo: 'interpretation' | 'narrative_delta'; texto: string }
  | ({ tipo: 'clarification' } & CopilotClarification)
  | { tipo: 'intent_diff'; mantenidos: string[]; cambiados: string[] }
  | { tipo: 'block_started' | 'block_done' | 'block_failed'; id: number; nombre: string }
  | { tipo: 'cards'; firma: string; tarjetas?: CopilotResultView['tarjetas']; fiscales?: CopilotResultView['kpis_fiscales']; periodo_anterior?: CopilotResultView['periodo_anterior'] }
  | { tipo: 'table'; firma: string; bloque: CopilotResultBlock }
  | { tipo: 'chart'; firma: string; grafico: unknown }
  | { tipo: 'evidence_check'; estado: 'iniciado' | 'verificado' | 'sustituido'; texto?: string };

export type CopilotClarification = {
  texto: string;
  opciones: { etiqueta: string; pregunta: string; indice?: number }[];
};

export type CopilotProfile = 'auto' | 'luna' | 'terra' | 'sol';
export type CopilotExecution = {
  perfil: Exclude<CopilotProfile, 'auto'>;
  interpretacion?: string;
  pregunta_id?: number;
  resumen_determinista?: boolean;
  reintentos: ('terra' | 'sol')[];
  motivo?: 'evidencia' | 'alcance' | null;
};

class ErrorTurnoCopilot extends Error {
  readonly status: number;
  readonly pendiente: boolean;
  constructor(status: number, detail: string, pendiente = false) { super(detail); this.status = status; this.pendiente = pendiente; }
}

async function leerFlujoCopilot<T>(payload: object, notificar: (evento: CopilotStreamEvent) => void): Promise<T> {
  const { data: { session } } = await supabase.auth.getSession();
  const controlador = new AbortController();
  let reloj = setTimeout(() => controlador.abort(), 30_000);
  let lector: ReadableStreamDefaultReader<Uint8Array> | undefined;
  try {
    const respuesta = await fetch(api.getUri({ url: '/copilot/chat/stream' }), {
      method: 'POST', headers: {
        Accept: 'text/event-stream', 'Content-Type': 'application/json',
        ...(session?.access_token ? { Authorization: `Bearer ${session.access_token}` } : {}),
      }, body: JSON.stringify(payload), signal: controlador.signal,
    });
    if (!respuesta.ok || !respuesta.body || !respuesta.headers.get('content-type')?.includes('text/event-stream')) {
      throw new Error('Canal incremental no disponible');
    }
    lector = respuesta.body.getReader();
    const decoder = new TextDecoder();
    let pendiente = '';
    while (true) {
      const { done, value } = await lector.read();
      if (done) break;
      clearTimeout(reloj);
      reloj = setTimeout(() => controlador.abort(), 30_000);
      pendiente = (pendiente + decoder.decode(value, { stream: true })).replace(/\r\n/g, '\n');
      let limite = pendiente.indexOf('\n\n');
      while (limite >= 0) {
        const marco = pendiente.slice(0, limite).split('\n');
        pendiente = pendiente.slice(limite + 2);
        const nombre = marco.find(linea => linea.startsWith('event:'))?.slice(6).trim();
        const cuerpo = marco.filter(linea => linea.startsWith('data:')).map(linea => linea.slice(5).trimStart()).join('\n');
        if (nombre && cuerpo) {
          const datos = JSON.parse(cuerpo);
          if (nombre === 'done') {
            if (!Number.isInteger(datos.message_id)) throw new Error('Falta el identificador de la respuesta');
            return datos as T;
          }
          if (nombre === 'request_error') throw new ErrorTurnoCopilot(datos.status, datos.detail, datos.pendiente === true);
          if (nombre === 'transport_unavailable') throw new Error('Canal incremental no disponible');
          notificar({ ...datos, tipo: nombre } as CopilotStreamEvent);
        }
        limite = pendiente.indexOf('\n\n');
      }
      if (pendiente.length > 4_000_000) throw new Error('Evento incremental demasiado grande');
    }
    throw new Error('El canal se cerró antes de recibir la respuesta definitiva');
  } finally {
    clearTimeout(reloj);
    if (lector) void lector.cancel().catch(() => undefined);
    controlador.abort();
  }
}

export async function enviarCopilot<T>(payload: { request_id: string } & Record<string, unknown>, notificar: (evento: CopilotStreamEvent) => void): Promise<T> {
  try {
    return await leerFlujoCopilot<T>(payload, notificar);
  } catch (error) {
    // Los errores de negocio no se vuelven a ejecutar. Si se perdió el canal
    // sí se repite el POST original, siempre con el mismo request_id.
    if (error instanceof ErrorTurnoCopilot && !error.pendiente) throw error;
    try {
      return (await api.post<T>('/copilot/chat', payload, { timeout: 150_000 })).data;
    } catch (respuesta) {
      if (!axios.isAxiosError(respuesta) || respuesta.response?.status !== 409 || !respuesta.response.headers['retry-after']) throw respuesta;
      // Si el primer worker conserva el bloqueo, esperar sin lanzar más cálculos.
      const hasta = Date.now() + 150_000;
      while (Date.now() < hasta) {
        await new Promise(resolve => setTimeout(resolve, 3_000));
        const { data } = await api.get<T | null>(`/copilot/chat/turns/${payload.request_id}`, { timeout: 10_000 });
        if (data) return data;
      }
      throw new Error('El turno sigue pendiente. Puedes reintentarlo sin duplicar la pregunta.', { cause: respuesta });
    }
  }
}

export type CopilotCell = string | number | boolean | null;
export type CopilotAccion = { id: string | null; etiqueta: string; texto?: string; motivo?: string };
export type CopilotFilaInteractiva = { nombre: string; grafico: string; opciones: CopilotAccion[] };
export type CopilotInteraccion = {
  fijable: boolean;
  filas: Record<string, Record<string, CopilotFilaInteractiva>>;
  filtros: { nombre: string; valor: string; accion: CopilotAccion }[];
  sugerencias: CopilotAccion[];
};
export type CopilotTurnoVisual =
  | { accion_message_id: number; accion_id: string }
  | { vista_fijada_id: number }
  | { senal_id: number };
export type CopilotVistaFijada = { id: number; refresh_message_id: number; titulo: string; filtros: { nombre: string; valor: string }[] };
export type CopilotBriefing = {
  activo: boolean;
  primera_visita: boolean;
  senales: { id: number; titulo: string; impacto_eur: number; impacto_tipo: string; cita: string }[];
};

export async function listarCopilotVistas() {
  return (await api.get<CopilotVistaFijada[]>('/copilot/vistas')).data;
}
export async function fijarCopilotVista(messageId: number) {
  return (await api.post<CopilotVistaFijada>('/copilot/vistas', { message_id: messageId })).data;
}
export async function quitarCopilotVista(id: number) {
  await api.delete(`/copilot/vistas/${id}`);
}
export async function abrirCopilotBriefing() {
  return (await api.post<CopilotBriefing>('/copilot/briefing/visita')).data;
}
export async function cambiarCopilotBriefing(activo: boolean) {
  await api.put('/copilot/briefing/preferencia', { activo });
}
export interface CopilotResultBlock {
  clave: string;
  titulo: string;
  estado: 'calculado' | 'sin_datos' | 'error' | 'no_disponible';
  detalle: string | null;
  columnas: { clave: string; etiqueta: string; unidad: string }[];
  filas: CopilotCell[][];
  limitado: boolean;
  periodo_actual?: { etiqueta: string } | null;
  periodo_anterior?: { etiqueta: string } | null;
}
export interface CopilotResultView {
  version: 1;
  metrica: string;
  unidad: string;
  periodo_actual: { inicio: string; fin: string; etiqueta: string } | null;
  periodo_anterior: { inicio: string; fin: string; etiqueta: string } | null;
  ultimo_dato: string | null;
  filtros: { nombre: string; valor: CopilotCell }[];
  bloques: CopilotResultBlock[];
  aviso: string | null;
  actualizable?: boolean;
  interaccion?: CopilotInteraccion;
  indicadores?: unknown;
  tarjetas?: { clave: string; etiqueta: string; unidad: string; valor: number | null }[];
  grafico?: unknown;
  perfil?: 'ejecutivo_fiscal';
  introduccion?: string;
  comparabilidad?: string | null;
  kpis_fiscales?: {
    clave: string;
    etiqueta: string;
    unidad: 'eur' | 'porcentaje';
    actual: number | null;
    anterior: number | null;
    diferencia: number | null;
    relativa: number | null;
  }[];
}

export interface CopilotPendingTurn {
  accion_message_id?: number;
  accion_id?: string;
  vista_fijada_id?: number;
  senal_id?: number;
  aclaracion_message_id?: number;
  aclaracion_indice?: number;
  request_id: string;
  model_preference: CopilotProfile | 'fast' | 'thinking' | 'ultra_thinking';
  perfil_reintento?: 'terra' | 'sol';
  libreria_doc_ids: number[];
  refresh_message_id?: number;
}

export interface CopilotCapabilities {
  inventario_disponible: boolean;
  ventas_disponibles: boolean;
  abc_ventas_disponible: boolean;
}

export const getCopilotChats = async (): Promise<CopilotChat[]> => {
  const response = await api.get('/copilot/chats');
  return response.data;
};

export const getCopilotCapabilities = async (): Promise<CopilotCapabilities> => {
  const response = await api.get('/copilot/capabilities');
  return response.data;
};

export const createCopilotChat = async (): Promise<CopilotChat> => {
  const response = await api.post('/copilot/chats');
  return response.data;
};

export const getCopilotChatHistory = async (chatId: number): Promise<CopilotMessage[]> => {
  const response = await api.get(`/copilot/chats/${chatId}`, { params: { structured: true } });
  return response.data;
};

export const deleteCopilotChat = async (chatId: number): Promise<{ success: boolean }> => {
  const response = await api.delete(`/copilot/chats/${chatId}`);
  return response.data;
};

export const getExecutiveDashboard = async (
  period: DashboardPeriod = 'fytd',
  filters: DashboardFilters = {},
  breakdown: DashboardBreakdownDimension = 'comercial',
): Promise<DashboardExecutiveResponse> => {
  const params: Record<string, string> = { period, breakdown };
  Object.entries(filters).forEach(([key, value]) => { if (value) params[key] = value; });
  const response = await api.get('/analytics/dashboard-executive', { params });
  return response.data;
};

export const renameCopilotChat = async (chatId: number, titulo: string): Promise<CopilotChat> => {
  const response = await api.put(`/copilot/chats/${chatId}`, { titulo });
  return response.data;
};

export const getBusinessContext = async (): Promise<string> => {
  const response = await api.get('/copilot/context');
  return response.data.contexto_negocio;
};

export const updateBusinessContext = async (contexto_negocio: string): Promise<{ success: boolean }> => {
  const response = await api.put('/copilot/context', { contexto_negocio });
  return response.data;
};

export const uploadBusinessDocument = async (file: File): Promise<{ success: boolean, extracted_text: string, full_context: string }> => {
  const formData = new FormData();
  formData.append('file', file);
  
  const response = await api.post('/copilot/context/upload', formData, {
    headers: {
      'Content-Type': 'multipart/form-data',
    },
  });
  return response.data;
};

// --- Agent Settings ---
export interface AgentSettings {
  fase1_active: boolean;
  fase2_active: boolean;
}

export const getAgentSettings = async (): Promise<AgentSettings> => {
  const response = await api.get('/agent-settings');
  return response.data;
};

export const updateAgentSettings = async (settings: AgentSettings): Promise<AgentSettings> => {
  const response = await api.post('/agent-settings', settings);
  return response.data;
};

export interface AgentInsight {
  id: number;
  fecha: string;
  fase1_raw_json?: string;
  fase1_maria_md?: string;
  fase1_lucia_md?: string;
  fase1_mattia_md?: string;
  fase2_ceo_markdown?: string;
}

export const getLatestAgentInsight = async (): Promise<AgentInsight | null> => {
  try {
    const response = await api.get('/agents/insights');
    return response.data;
  } catch (error: unknown) {
    if (axios.isAxiosError(error) && error.response?.status === 404) return null;
    throw error;
  }
};

export const getAllAgentInsights = async (): Promise<AgentInsight[]> => {
  const response = await api.get('/agents/insights/history');
  return response.data;
};

export const runAgentAnalysis = async (): Promise<AgentInsight> => {
  const response = await api.post('/agents/run');
  return response.data;
};

export type AgentWorkState = 'pendiente' | 'trabajando' | 'preparado' | 'completado' | 'error' | 'interrumpido' | 'omitido';
export interface AgentExecution {
  run_id: string;
  estado: 'ejecutando' | 'completada' | 'error' | 'interrumpida';
  etapa: string;
  agentes: Record<'maria' | 'lucia' | 'mattia' | 'ceo', AgentWorkState>;
  inicio: string;
  actualizado_en: string;
  informe_id: number | null;
}
export const getAgentExecution = async (signal?: AbortSignal): Promise<AgentExecution | null> => {
  const response = await api.get('/agents/execution', { signal });
  return response.data;
};
export interface AgentExecutionHistoryMember {
  agent_name: 'maria' | 'lucia' | 'mattia' | 'ceo';
  estado: AgentWorkState;
  etapa_final: string;
  inicio: string | null;
  fin: string | null;
  duracion_ms: number | null;
  error_code: string | null;
}
export interface AgentExecutionHistory {
  run_id: string;
  estado: AgentExecution['estado'];
  etapa_final: string;
  inicio: string;
  fin: string | null;
  duracion_ms: number | null;
  informe_id: number | null;
  error_code: string | null;
  agentes: AgentExecutionHistoryMember[];
}
export const getAgentExecutionHistory = async (limit = 20): Promise<AgentExecutionHistory[]> => {
  const response = await api.get('/agents/executions/history', { params: { limit } });
  return response.data;
};
export type OfficeVivaFilters = Partial<Record<'pm' | 'seccion' | 'marca' | 'articulo', string>>;
export type OfficeVivaFilterOption = { value: string; label: string };
export const getOfficeVivaData = async (filters: OfficeVivaFilters = {}) => (await api.get('/agents/office-viva', { params: filters })).data;
export const getOfficeVivaFilterOptions = async (): Promise<Record<string, OfficeVivaFilterOption[]>> => (await api.get('/agents/office-viva/filter-options')).data;
export const searchOfficeVivaArticles = async (articleQuery: string): Promise<OfficeVivaFilterOption[]> => (await api.get('/agents/office-viva/filter-options', { params: { article_query: articleQuery } })).data.articulo || [];
export const getOfficeVivaDrill = async (chart: string, key: string, filters: OfficeVivaFilters = {}) => (await api.get('/agents/office-viva/drill', { params: { chart, key, ...filters } })).data;
export const updateOfficeVivaAlert = async (signalId: string, payload: { status?: 'abierta' | 'reconocida' | 'resuelta'; owner?: string; feedback?: 'util' | 'no_util' | null }) => (await api.patch(`/agents/signals/${encodeURIComponent(signalId)}/office`, payload)).data;
export const updateOfficeVivaDeadStockAlert = async (productManager: string, payload: { status?: 'abierta' | 'reconocida' | 'resuelta'; owner?: string; feedback?: 'util' | 'no_util' | null }) => (await api.patch('/agents/office-viva/dead-stock', payload, { params: { product_manager: productManager } })).data;
export const updateAgentDecisionStep = async (decisionId: string, stepId: number, completado: boolean) => (await api.patch(`/agents/decisions/${encodeURIComponent(decisionId)}/steps/${stepId}`, { completado })).data;
export const notifyAgentProductManager = async (productManager: string) => (await api.post(`/agents/notifications/product-manager/${encodeURIComponent(productManager)}`)).data;
export const downloadOfficeVivaDeadInventory = async (): Promise<void> => {
  const response = await api.get('/agents/office-viva/inventory-export', { responseType: 'blob' });
  const url = window.URL.createObjectURL(response.data);
  const link = document.createElement('a'); link.href = url; link.download = 'aging_muerto_mas_180_dias.csv'; link.click(); window.URL.revokeObjectURL(url);
};

export const ensureDailyAgentReport = async (): Promise<AgentInsight> => {
  const response = await api.post('/agents/daily/ensure');
  return response.data;
};

export interface AgentStudySection {
  title: string;
  summary: string;
  rows?: Array<Record<string, string | number | null>>;
  metrics?: Record<string, number | null>;
  methodology?: string | string[];
  regression?: Record<string, string | number | boolean | null>;
  distribution?: Record<string, number | null>;
  weekday_seasonality?: Array<Record<string, string | number | null>>;
  series?: Array<Record<string, string | number | null>>;
}

export interface AgentStudies {
  agent: string;
  generated_at: string;
  source_date?: string;
  period?: { start: string; end: string };
  focus?: string;
  tabs: Record<string, AgentStudySection>;
  data_quality?: Record<string, string | number | boolean | null>;
  limitations: string[];
}

export const getAgentStudies = async (agentName: string): Promise<AgentStudies> => {
  const response = await api.get(`/agents/${agentName}/studies`);
  return response.data;
};

export interface AgentInvestigation {
  report: string | null;
  mode: 'verified' | 'fallback' | 'blocked';
  verification: { valid: boolean; orphan_numbers: string[]; uncited_claims?: Array<{ line: number; numbers: string[] }> };
}

export const runAgentInvestigation = async (agentName: string, question: string): Promise<AgentInvestigation> => {
  const response = await api.post(`/agents/${agentName}/investigations`, { question });
  return response.data;
};

export interface AgentDataReadiness {
  registros_ventas: number;
  productos_con_ventas: number;
  clientes_con_ventas: number;
  fecha_minima?: string;
  fecha_maxima?: string;
  ventas_sin_cliente: number;
  ventas_sin_familia: number;
  ventas_negativas: number;
  productos_con_inventario: number;
  unidades_stock: number;
  inventario_eur: number;
  productos_catalogo: number;
  ventas_disponibles: boolean;
  clientes_disponibles: boolean;
  inventario_disponible: boolean;
  compras_disponibles: boolean;
  nota_compras: string;
  completitud_dimensiones_pct: number;
}

export const getAgentDataReadiness = async (): Promise<AgentDataReadiness> => {
  const response = await api.get('/agents/readiness');
  return response.data;
};

export type ImpactType = 'realizado' | 'en_riesgo' | 'capital';
export type SignalState = 'nueva' | 'persistente' | 'resuelta' | 'descartada';
export type SignalNature = 'riesgo' | 'oportunidad';

export interface AgentSignalRecord {
  id: number;
  agente: string;
  detector: string;
  entidad_tipo: string;
  entidad_id: string;
  periodo_inicio: string;
  periodo_fin: string;
  severidad: number;
  impacto_eur: number;
  impacto_tipo: ImpactType;
  impacto_ponderado_eur: number;
  naturaleza: SignalNature;
  confianza: number;
  estado: SignalState;
  episodio_id?: number | null;
  primera_deteccion: string;
  ultima_deteccion: string;
  evidencia?: string;
  enlaces?: Array<Record<string, unknown>>;
  feedback?: Array<Record<string, unknown>>;
}

export interface AgentEpisodeRecord {
  id: number;
  titulo: string;
  entidad: { tipo: string; id: string };
  severidad_max: number;
  impactos: { realizado_eur: number; en_riesgo_eur: number; capital_eur: number; ponderado_eur: number };
  estado: 'abierto' | 'resuelto' | 'descartado';
  primera_deteccion: string;
  ultima_deteccion: string;
  senales: Array<AgentSignalRecord & { entidad: { tipo: string; id: string } }>;
  enlaces: Array<{ origen_id: number; destino_id: number; tipo_relacion: string; regla: string; solape_dias: number }>;
  decisiones?: AgentDecisionRecord[];
}

export interface AgentDecisionRecord {
  id: number;
  episodio_id?: number | null;
  signal_id?: number | null;
  titulo: string;
  descripcion: string;
  responsable: string;
  metrica_objetivo: string;
  valor_objetivo?: number | null;
  horizonte_fecha: string;
  origen: 'ceo' | 'usuario';
  estado: 'propuesta' | 'aceptada' | 'en_curso' | 'completada' | 'descartada';
  resultado_texto?: string | null;
}

export interface AgentQualityMetric {
  detector: string;
  senales_emitidas: number;
  activas: number;
  resueltas: number;
  descartadas: number;
  feedback_registros: number;
  conclusivo: boolean;
  tasa_falso_positivo?: number | null;
  tasa_feedback?: number | null;
  dias_medianos_primer_feedback?: number | null;
  euros_senalados: Record<ImpactType, number>;
  euros_cubiertos_decision: number;
}

export interface AgentEpisodeListResponse {
  items: AgentEpisodeRecord[];
  diff_diario?: { nuevos: number; empeoran: number; resueltos: number; disponible: boolean };
}

export const getAgentEpisodes = async (): Promise<AgentEpisodeListResponse> => (await api.get('/agents/episodes')).data;
export const getAgentEpisode = async (episodeId: number): Promise<AgentEpisodeRecord> => (await api.get(`/agents/episodes/${episodeId}`)).data;
export const getAgentSignal = async (signalId: number): Promise<AgentSignalRecord & { episodio?: AgentEpisodeRecord }> => (await api.get(`/agents/signals/${signalId}`)).data;
export const getAgentDecisions = async (): Promise<{ items: AgentDecisionRecord[] }> => (await api.get('/agents/decisions')).data;
export const getAgentQuality = async (): Promise<{ por_detector: AgentQualityMetric[] }> => (await api.get('/agents/quality')).data;
export const createAgentFeedback = async (signalId: number, veredicto: 'util' | 'ya_conocida' | 'no_accionable' | 'falso_positivo', motivo?: string) => api.post(`/agents/signals/${signalId}/feedback`, { veredicto, motivo });
export const discardAgentSignal = async (signalId: number, motivo: string, veredicto: 'no_accionable' | 'falso_positivo' = 'no_accionable') => api.post(`/agents/signals/${signalId}/discard`, { motivo, veredicto });
export const createAgentDecision = async (payload: { episodio_id?: number; signal_id?: number; titulo: string; descripcion?: string; responsable?: string; metrica_objetivo?: string; horizonte_fecha: string }) => (await api.post('/agents/decisions', payload)).data;
export const updateAgentDecision = async (decisionId: number, payload: Partial<Pick<AgentDecisionRecord, 'estado' | 'responsable' | 'metrica_objetivo' | 'valor_objetivo' | 'horizonte_fecha' | 'resultado_texto'>>) => (await api.patch(`/agents/decisions/${decisionId}`, payload)).data;
export interface AgentNotificationRecipient { id: number; product_manager: string | null; nombre: string; email: string; activo: boolean; }
export const getAgentNotificationRecipients = async (): Promise<{ items: AgentNotificationRecipient[] }> => (await api.get('/agents/notification-recipients')).data;
export const getAgentNotificationProductManagers = async (): Promise<{ items: string[] }> => (await api.get('/agents/notification-recipients/product-managers')).data;
export const createAgentNotificationRecipient = async (payload: Omit<AgentNotificationRecipient, 'id'>) => (await api.post('/agents/notification-recipients', payload)).data;
export const deleteAgentNotificationRecipient = async (recipientId: number) => api.delete(`/agents/notification-recipients/${recipientId}`);
export interface BusinessRuleRecord { id: number; clave: string; ambito_tipo: string; ambito_id?: string | null; valor_num?: number | null; valor_texto?: string | null; valor_json?: string | null; vigente_desde: string; vigente_hasta?: string | null; }
export const getBusinessRules = async (): Promise<{ items: BusinessRuleRecord[] }> => (await api.get('/agents/business-rules')).data;
export const createBusinessRule = async (payload: Omit<BusinessRuleRecord, 'id'>) => (await api.post('/agents/business-rules', payload)).data;
export const updateBusinessRule = async (ruleId: number, payload: Omit<BusinessRuleRecord, 'id'>) => (await api.patch(`/agents/business-rules/${ruleId}`, payload)).data;
export const deleteBusinessRule = async (ruleId: number) => api.delete(`/agents/business-rules/${ruleId}`);

export interface OnboardingProgress {
  flujo: 'control_ia_tour' | 'control_ia_setup';
  estado: 'pendiente' | 'completado' | 'saltado';
  paso_ultimo: number;
  updated_at?: string | null;
}

export const getOnboardingProgress = async (flow: OnboardingProgress['flujo']): Promise<OnboardingProgress> => (await api.get(`/agents/onboarding/${flow}`)).data;
export const updateOnboardingProgress = async (flow: OnboardingProgress['flujo'], payload: Omit<OnboardingProgress, 'flujo' | 'updated_at'> & { evento: 'inicio' | 'paso' | 'abandono' | 'finalizacion' | 'elemento_completado'; detalle?: string }) => (await api.put(`/agents/onboarding/${flow}`, payload)).data;
export interface ControlIaSetupItem { id: string; bloqueante: boolean; completado: boolean; disponible?: boolean; destino: string; texto: string; }
export const getControlIaSetup = async (): Promise<{ items: ControlIaSetupItem[]; bloqueantes_completados: boolean }> => (await api.get('/agents/setup-checklist')).data;

export type MarginMetric = 'mg' | 'mgd';
export type MarginWindow = 'fytd' | '30d' | '90d';
export interface MarginOverview { periodo: { inicio: string; fin: string; anterior_inicio: string; anterior_fin: string }; actual: Record<string, number | null>; anterior: Record<string, number | null>; variacion: Record<string, number | null>; top10_mgd_positivo_pct: number | null; serie_diaria: Array<{ fecha: string; ventas_eur: number; mg_eur: number; mgd_eur: number; mg_pct: number | null; mgd_pct: number | null; }>; }
export interface MarginBridge { metrica: MarginMetric; efecto_precio_eur: number; efecto_coste_eur: number; efecto_mix_residual_eur: number; delta_margen_eur: number; nota: string; }
export interface MarginSignal { id: number; detector: string; entidad_tipo: string; entidad_id: string; severidad: number; impacto_eur: number; impacto_tipo: string; impacto_ponderado_eur: number; episodio_id?: number | null; episodio_titulo?: string | null; }
export const getMarginOverview = async (ventana: MarginWindow): Promise<MarginOverview> => (await api.get('/margin/overview', { params: { ventana } })).data;
export const getMarginBridge = async (metrica: MarginMetric, ventana: MarginWindow): Promise<MarginBridge> => (await api.get('/margin/bridge', { params: { metrica, ventana } })).data;
export const getMarginSignals = async (): Promise<{ senales: MarginSignal[]; mattia_markdown?: string | null }> => (await api.get('/margin/signals')).data;
export interface MarginConcentration { total_eur: number; total_positivo_eur: number; top10_eur: number; top10_total_pct: number | null; top10_positivos_pct: number | null; skus_50_pct: number | null; skus_80_pct: number | null; hhi: number; filas: Array<{ sku: string; nombre: string; familia: string; product_manager: string; ventas_eur: number; margen_eur: number; tasa_margen_pct: number | null; peso_total_pct: number | null; peso_acumulado_pct: number | null; peso_sobre_positivos_pct: number | null; }>; nota_unidad: string; }
export const getMarginConcentration = async (metrica: MarginMetric, ventana: MarginWindow): Promise<MarginConcentration> => (await api.get('/margin/concentration', { params: { metrica, ventana, unidad: 'eur' } })).data;
export interface MarginEntity { entidad_tipo: string; entidad_id: string; serie_mensual: Array<{ mes: string; ventas_eur: number; mg_eur: number; mgd_eur: number; mg_pct: number | null; mgd_pct: number | null; }>; senales_activas: Array<{ id: number; detector: string; severidad: number; impacto_ponderado_eur: number; }>; }
export const getMarginEntity = async (tipo: string, id: string): Promise<MarginEntity> => (await api.get(`/margin/entity/${encodeURIComponent(tipo)}/${encodeURIComponent(id)}`)).data;

// --- Agent Chat ---
export interface AgentChatMessage {
  role: 'user' | 'assistant';
  content: string;
}

export const getAgentChat = async (agentName: string): Promise<AgentChatMessage[]> => {
  const response = await api.get(`/agents/${agentName}/chat`);
  return response.data;
};

export const sendAgentMessage = async (agentName: string, history: AgentChatMessage[], signalId?: number): Promise<{ reply: string; suggestions?: string[] }> => {
  const response = await api.post(`/agents/${agentName}/chat`, { history, ...(signalId ? { signal_id: signalId } : {}) });
  return response.data;
};
