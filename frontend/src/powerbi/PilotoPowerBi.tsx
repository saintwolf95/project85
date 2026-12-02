import { useEffect, useRef, useState } from 'react';
import { BrowserCacheLocation, PublicClientApplication } from '@azure/msal-browser';
import { models } from 'powerbi-client';
import type { Report, service } from 'powerbi-client';
import { FileChartColumn, KeyRound } from 'lucide-react';
import { capturarResumen } from './fuenteResumen';
import { fuenteInforme } from './fuenteSdk';
import { idTenant } from './informe';
import type { ConfiguracionPiloto } from './informe';
import { PanelResumenVista } from './PanelResumenVista';
import { ErrorResumen } from './resumenVista';
import { eventosCambioVista } from './estadoVista';

const permisos = ['https://analysis.windows.net/powerbi/api/Report.Read.All'];
const boton = 'inline-flex min-h-10 items-center justify-center gap-2 rounded-lg bg-cyan-700 px-3 py-2 text-sm font-medium text-white hover:bg-cyan-800 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-cyan-700 disabled:opacity-50';

function mensajeSeguro(error: unknown) {
  // Los fallos del SDK pueden traer información de diagnóstico del tenant, no mostrar ni registrar.
  return error instanceof ErrorResumen
    ? error.message : 'Power BI no permitió leer el visual. Comprueba el acceso y la exportación de datos resumidos, y vuelve a intentarlo.';
}

export default function PilotoPowerBi({ configuracion }: { configuracion: ConfiguracionPiloto }) {
  const { cliente, informeId, enlace, pagina, tituloPagina, visual, visualClientes } = configuracion;
  const contenedor = useRef<HTMLDivElement>(null);
  const botonResumen = useRef<HTMLButtonElement>(null);
  const conexion = useRef<{ oauth: PublicClientApplication; servicio: service.Service; informe?: Report; revision: number; solicitud: number; esperando: boolean; esperaCarga?: number; estadoResumen?: string }>(null);
  const [disponible, setDisponible] = useState(false);
  const [conectando, setConectando] = useState(false);
  const [vinculado, setVinculado] = useState(false);
  const [renderizado, setRenderizado] = useState(false);
  const [errorConexion, setErrorConexion] = useState('');
  const [abierto, setAbierto] = useState(false);
  const [leyendo, setLeyendo] = useState(false);
  const [aviso, setAviso] = useState('');
  const [captura, setCaptura] = useState<(Awaited<ReturnType<typeof capturarResumen>> & { revision: number }) | null>(null);

  useEffect(() => {
    const host = contenedor.current;
    if (!host) return;
    const instancia = {
      oauth: new PublicClientApplication({
        auth: {
          clientId: cliente,
          authority: `https://login.microsoftonline.com/${idTenant}`,
          redirectUri: `${window.location.origin}/powerbi-auth.html`,
        },
        cache: { cacheLocation: BrowserCacheLocation.MemoryStorage },
      }),
      servicio: window.powerbi,
      revision: 0, solicitud: 0, esperando: false,
    };
    conexion.current = instancia;
    void instancia.oauth.initialize().then(
      () => { if (conexion.current === instancia) setDisponible(true); },
      () => { if (conexion.current === instancia) setErrorConexion('No se pudo preparar la conexión con Microsoft. Puedes volver al visor normal.'); },
    );
    return () => {
      if (conexion.current === instancia) {
        window.clearTimeout(conexion.current.esperaCarga);
        conexion.current = null;
      }
      instancia.servicio.reset(host);
    };
  }, [cliente]);

  function conectar() {
    const sesion = conexion.current;
    const host = contenedor.current;
    if (!sesion || !host || conectando || leyendo) return;
    window.clearTimeout(sesion.esperaCarga);
    sesion.servicio.reset(host);
    sesion.informe = undefined;
    sesion.revision++;
    sesion.estadoResumen = undefined;
    setCaptura(null);
    setAbierto(false);
    setConectando(true);
    setVinculado(false);
    setRenderizado(false);
    setErrorConexion('');
    const conectado = (informe: Report) => conexion.current === sesion && sesion.informe === informe;

    void sesion.oauth.acquireTokenPopup({ scopes: permisos, prompt: 'select_account' }).then(credencial => {
      if (conexion.current !== sesion) return;
      const cuenta = credencial.account;
      if (!cuenta || !credencial.accessToken) throw new Error('Cuenta no disponible');
      const informe = sesion.servicio.embed(host, {
        type: 'report', id: informeId, embedUrl: enlace, pageName: pagina,
        tokenType: models.TokenType.Aad, accessToken: credencial.accessToken,
        permissions: models.Permissions.Read,
        eventHooks: { accessTokenProvider: async () => {
          if (!conectado(informe)) return null;
          try { return (await sesion.oauth.acquireTokenSilent({ account: cuenta, scopes: permisos })).accessToken; }
          catch { return null; }
        } },
      }) as Report;
      sesion.informe = informe;
      setVinculado(true);
      const fuente = fuenteInforme(informe, visualClientes ? [visual, visualClientes] : [visual]);
      const invalidarResumen = () => {
        sesion.estadoResumen = undefined;
        setCaptura(null);
        setAviso('Si cambiaste los filtros, vuelve a pulsar «Explícame esta vista».');
      };
      for (const evento of eventosCambioVista) {
        informe.on(evento, () => {
          if (!conectado(informe)) return;
          sesion.revision++;
          if (evento === 'pageChanged') setRenderizado(false);
          invalidarResumen();
        });
      }
      informe.on('rendered', () => {
        if (!conectado(informe)) return;
        window.clearTimeout(sesion.esperaCarga);
        setConectando(false);
        setRenderizado(true);
        setErrorConexion('');
        const estadoAnterior = sesion.estadoResumen;
        const solicitud = sesion.solicitud;
        if (!estadoAnterior || sesion.esperando) return;
        const sigueVisible = () => conectado(informe) && sesion.estadoResumen === estadoAnterior && sesion.solicitud === solicitud;
        void fuente.estadoVista().then(
          estado => { if (sigueVisible() && estado !== estadoAnterior) invalidarResumen(); },
          () => { if (sigueVisible()) invalidarResumen(); },
        );
      });
      informe.on('error', evento => {
        const detalle = evento?.detail as models.IError | undefined;
        if (!conectado(informe) || (detalle?.level !== models.TraceType.Fatal && sesion.esperando)) return;
        window.clearTimeout(sesion.esperaCarga);
        sesion.revision++;
        sesion.estadoResumen = undefined;
        setConectando(false);
        setRenderizado(false);
        setCaptura(null);
        setErrorConexion('El informe no está disponible en modo análisis. Revisa tu acceso en Microsoft o vuelve al visor normal.');
      });
      sesion.esperaCarga = window.setTimeout(() => {
        if (!conectado(informe)) return;
        setConectando(false);
        setErrorConexion('Power BI está tardando en responder. Prueba a reconectar o vuelve al visor normal.');
      }, 30_000);
    }).catch(() => {
      if (conexion.current !== sesion) return;
      setConectando(false);
      setErrorConexion('No se pudo iniciar sesión con Microsoft. Comprueba que la ventana emergente esté permitida y que tienes acceso al informe.');
    });
  }

  async function explicar() {
    const sesion = conexion.current;
    if (!sesion?.informe || sesion.esperando || !renderizado) return;
    const revision = sesion.revision;
    const solicitud = ++sesion.solicitud;
    const visible = () => conexion.current === sesion && solicitud === sesion.solicitud;
    sesion.esperando = true;
    sesion.estadoResumen = undefined;
    setLeyendo(true);
    setAbierto(true);
    setCaptura(null);
    setAviso('');
    try {
      const fuente = fuenteInforme(sesion.informe, visualClientes ? [visual, visualClientes] : [visual]);
      const nueva = await capturarResumen(
        fuente, pagina, visual, () => visible() && revision === sesion.revision, visualClientes, tituloPagina,
      );
      if (visible() && revision === sesion.revision) {
        sesion.estadoResumen = nueva.estado;
        setAviso('');
        setCaptura({ ...nueva, revision });
      }
    } catch (error) {
      if (visible()) setAviso(mensajeSeguro(error));
    } finally {
      sesion.esperando = false;
      if (conexion.current === sesion) setLeyendo(false);
    }
  }

  return (
    <div className="flex min-w-0 flex-1 flex-col gap-3 bg-slate-50 p-3 dark:bg-slate-950">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="min-w-0 text-sm">
          <p className="font-medium">Modo análisis · {tituloPagina}</p>
          <p className="text-xs text-slate-600 dark:text-slate-400">Abre una sesión nueva con Microsoft y ajusta los filtros aquí antes de resumir.</p>
        </div>
        <div className="flex flex-wrap gap-2">
          {(!vinculado || errorConexion) && <button type="button" className={boton} disabled={!disponible || conectando || leyendo} onClick={conectar}>
            <KeyRound aria-hidden="true" size={16} /> {conectando ? 'Conectando…' : vinculado ? 'Reconectar con Microsoft' : 'Conectar con Microsoft'}
          </button>}
          <button ref={botonResumen} type="button" className={boton} disabled={!renderizado || leyendo} aria-expanded={abierto} aria-controls={abierto ? 'powerbi-resumen-vista' : undefined} onClick={() => void explicar()}>
            <FileChartColumn aria-hidden="true" size={16} /> Explícame esta vista
          </button>
        </div>
      </div>
      {errorConexion && <p role="alert" className="text-sm text-red-700 dark:text-red-300">{errorConexion}</p>}
      <div className="relative grid min-w-0 flex-1 gap-3">
        <div ref={contenedor} className="min-h-[640px] min-w-0 overflow-hidden rounded-lg border border-slate-200 bg-white [&>iframe]:block [&>iframe]:min-h-[640px] [&>iframe]:w-full [&>iframe]:border-0 dark:border-slate-700 dark:bg-slate-900" />
        {abierto && <div className="min-w-0 xl:absolute xl:inset-y-0 xl:right-0 xl:z-10 xl:w-[clamp(20rem,31vw,30rem)] xl:rounded-xl xl:shadow-2xl">
          <PanelResumenVista captura={captura} aviso={aviso} leyendo={leyendo} cerrar={() => {
            if (conexion.current) {
              conexion.current.solicitud++;
              conexion.current.estadoResumen = undefined;
            }
            setAbierto(false);
            setCaptura(null);
            botonResumen.current?.focus();
          }} />
        </div>}
      </div>
    </div>
  );
}
