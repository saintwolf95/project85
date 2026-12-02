import { lazy, Suspense, useRef, useState } from 'react';
import { BarChart3, ExternalLink, FileChartColumn, Maximize2, RefreshCw } from 'lucide-react';
import { useAccess } from '../context/useAccess';
import { configurarPiloto, enlaceInforme } from '../powerbi/informe';

const PilotoPowerBi = lazy(() => import('../powerbi/PilotoPowerBi'));
const buttonClass = 'inline-flex min-h-10 items-center justify-center gap-2 rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm font-medium hover:bg-slate-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand-blue dark:border-slate-600 dark:bg-slate-900 dark:hover:bg-slate-800';

export function PowerBi() {
  const perfil = useAccess();
  return <InformePowerBi key={`${perfil.id}:${perfil.empresa_id ?? ''}`} empresa={perfil.empresa_id} />;
}

function InformePowerBi({ empresa }: { empresa?: number }) {
  const [reloadId, setReloadId] = useState(0);
  const [error, setError] = useState('');
  const [analisis, setAnalisis] = useState(false);
  const reportRef = useRef<HTMLDivElement>(null);
  const configuracion = configurarPiloto(empresa);
  const modoAnalisis = analisis && !!configuracion;

  const fullScreen = async () => {
    setError('');
    try {
      if (!reportRef.current?.requestFullscreen) {
        setError('Este navegador no permite pantalla completa. Puedes abrir el informe en Power BI.');
        return;
      }
      await reportRef.current.requestFullscreen();
    } catch {
      setError('No se pudo abrir la pantalla completa. Puedes abrir el informe en Power BI.');
    }
  };

  return (
    <section className="flex min-h-full min-w-0 flex-col gap-4" aria-labelledby="powerbi-title">
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 id="powerbi-title" className="flex items-center gap-2 text-xl font-semibold text-slate-900 dark:text-white">
            <BarChart3 aria-hidden="true" size={23} /> Power BI Services
          </h1>
          <p className="mt-1 text-sm text-slate-600 dark:text-slate-300">Informe corporativo · Acceso privado con Microsoft</p>
        </div>
        <div className="flex flex-wrap gap-2">
          {configuracion && <button type="button" className={buttonClass} onClick={() => { setError(''); setAnalisis(!analisis); }}>
            <FileChartColumn aria-hidden="true" size={16} /> {modoAnalisis ? 'Volver al visor normal' : 'Activar modo análisis'}
          </button>}
          {!modoAnalisis && <button type="button" className={buttonClass} onClick={() => { setError(''); setReloadId(value => value + 1); }}>
            <RefreshCw aria-hidden="true" size={16} /> Recargar vista
          </button>}
          <button type="button" className={buttonClass} onClick={() => void fullScreen()}>
            <Maximize2 aria-hidden="true" size={16} /> Pantalla completa
          </button>
          <a className={buttonClass} href={enlaceInforme} target="_blank" rel="noopener noreferrer">
            <ExternalLink aria-hidden="true" size={16} /> Abrir en Power BI
          </a>
        </div>
      </header>

      <p className="rounded-xl border border-slate-200 bg-white p-3 text-sm leading-relaxed text-slate-600 dark:border-slate-700 dark:bg-slate-900/50 dark:text-slate-300">
        Inicia sesión con tu propia cuenta corporativa de Microsoft si el informe lo solicita.
        Necesitas permiso y la licencia correspondiente en Power BI; tu acceso a Five Minutes no los sustituye.
        Si no aparece la ventana de inicio de sesión o el informe no carga, usa «Abrir en Power BI».
      </p>
      {error && <p role="alert" className="text-sm text-red-700 dark:text-red-300">{error}</p>}

      <div ref={reportRef} className="flex min-h-[640px] flex-1 overflow-hidden rounded-xl border border-slate-200 bg-white fullscreen:rounded-none dark:border-slate-700">
        {modoAnalisis && configuracion ? (
          <Suspense fallback={<p className="p-4" role="status">Preparando el modo análisis…</p>}>
            <PilotoPowerBi configuracion={configuracion} />
          </Suspense>
        ) : <iframe
          key={reloadId}
          src={enlaceInforme}
          title="Informe corporativo privado de Power BI"
          className="min-h-[640px] w-full flex-1 border-0"
          allow="fullscreen"
          allowFullScreen
          referrerPolicy="strict-origin-when-cross-origin"
        />}
      </div>
      <p className="text-xs text-slate-500 dark:text-slate-400">
        Los datos y las exportaciones del informe son gestionados por Power BI.
        «Recargar vista» vuelve a abrir el informe, no ejecuta una actualización de su modelo de datos.
      </p>
    </section>
  );
}
