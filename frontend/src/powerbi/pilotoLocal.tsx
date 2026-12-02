import { useState } from 'react';
import { createRoot } from 'react-dom/client';
import '../index.css';
import { configurarCopiaLocal } from './copiaDiagnostico';
import type { ConfiguracionPiloto } from './informe';
import PilotoPowerBi from './PilotoPowerBi';

export function PrevisualizacionPowerBi() {
  const [enlace, setEnlace] = useState('');
  const [configuracion, setConfiguracion] = useState<ConfiguracionPiloto | null>(null);
  const [aviso, setAviso] = useState('');

  return (
    <main className="mx-auto flex min-h-screen max-w-[1800px] flex-col gap-4 bg-white p-4 text-slate-900">
      <header>
        <h1 className="text-xl font-semibold">Five Minutes · Power BI Services</h1>
        <p className="text-sm text-slate-600">Vista previa local con la copia privada. No modifica el informe ni la app en producción.</p>
      </header>
      <form className="flex flex-wrap items-end gap-3" onSubmit={evento => {
        evento.preventDefault();
        const copia = configurarCopiaLocal(enlace, import.meta.env.VITE_POWERBI_DIAGNOSTICO_CLIENTE, import.meta.env.DEV, location.origin);
        if (!copia) {
          setConfiguracion(null);
          setAviso('Introduce el enlace privado de «G01 - Prueba Copilot», distinto del informe original.');
          return;
        }
        setAviso('');
        setConfiguracion(copia);
      }}>
        <label className="flex min-w-0 flex-[1_1_26rem] flex-col gap-1 text-sm font-medium">
          Enlace privado de la copia
          <input type="url" required autoComplete="off" value={enlace} onChange={evento => {
            setEnlace(evento.target.value);
            setConfiguracion(null);
            setAviso('');
          }} className="min-h-10 rounded-lg border border-slate-300 px-3" placeholder="https://app.powerbi.com/groups/…/reports/…" />
        </label>
        <button type="submit" className="min-h-10 rounded-lg bg-cyan-700 px-3 text-sm font-medium text-white hover:bg-cyan-800">
          Abrir modo análisis
        </button>
      </form>
      {aviso && <p role="alert" className="text-sm text-red-700">{aviso}</p>}
      {configuracion && <PilotoPowerBi key={configuracion.enlace} configuracion={configuracion} />}
    </main>
  );
}

if (import.meta.env.DEV && location.origin === 'http://localhost:4000' && import.meta.env.VITE_POWERBI_DIAGNOSTICO_CLIENTE) {
  createRoot(document.getElementById('root')!).render(<PrevisualizacionPowerBi />);
} else {
  document.getElementById('root')!.textContent = 'Vista previa disponible solo en el servidor local de pruebas configurado.';
}
